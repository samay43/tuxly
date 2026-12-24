"""Installs and removes packages from the distribution's repositories, with dnf or apt."""

import re
import shutil
from typing import Any

from .base import Change, ChangeTool, Label, ToolFailed, ToolInputError
from .changing import REASON, check_reason, shorten
from .root_helper import ask_helper
from .runner import SEARCH_PATH, run_command, truncate

# The helper checks the names again by itself.
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]{0,127}")
MAX_PACKAGES = 20
PREVIEW_TIMEOUT = 120
OPERATIONS = ("install", "remove")
# Removing these, or one that takes them along, can leave a system without a desktop or network.
IMPORTANT = re.compile(
    r"(?:kernel(?:-core)?|linux-image\S*|grub2?\S*|shim\S*|systemd|sudo|polkit|dbus\S*|bash|glibc|"
    r"libc6|NetworkManager|network-manager|gnome-shell|gdm3?|plasma-workspace|plasma-desktop|"
    r"sddm|lightdm|xorg-x11-server\S*|mutter|kwin\S*|mesa\S*|pipewire|wireplumber|"
    r"ubuntu-desktop\S*|dnf5?|apt|rpm|dpkg|flatpak)"
)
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
        details=truncate(plan),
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
)
