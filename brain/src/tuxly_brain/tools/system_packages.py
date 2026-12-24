"""Installs and removes packages from the distribution's repositories, with dnf or apt."""

import re
import shutil
from typing import Any

from .base import Change, ChangeTool, Effect, Label, ToolFailed, ToolInputError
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
# Without these the computer may not start, and no backup can bring them back.
STARTUP = re.compile(
    r"(?:kernel(?:-core|-modules\S*)?|linux-(?:image|modules|generic)\S*|grub\S*|shim\S*|"
    r"systemd-boot\S*|dracut|initramfs-tools\S*|systemd)"
)
MAX_SHOWN = 15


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
        plan = re.sub(r"^(?:NOTE:.*|  .*(?:root|locking|relevance).*|Reading .*|Building .*)\n",
                      "", plan, flags=re.M).strip()  # fmt: skip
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
        can_stop_startup=any(map(STARTUP.fullmatch, removed)),
    )


def _installed() -> set[str]:
    """The names of all installed packages."""
    if package_manager() == "dnf":
        result = run_command(["rpm", "-qa", "--queryformat", "%{NAME}\\n"], PREVIEW_TIMEOUT)
        names = set(result.stdout.split())
    else:
        # "ii" means installed. A removed package can stay on the list for its settings.
        columns = "--showformat=${db:Status-Abbrev}\\t${Package}\\n"
        result = run_command(["dpkg-query", "--show", columns], PREVIEW_TIMEOUT)
        lines = [line.split() for line in result.stdout.splitlines()]
        names = {line[1] for line in lines if len(line) == 2 and line[0] == "ii"}
    if result.returncode != 0 or not names:
        raise ToolFailed(f"The installed packages can't be listed. {result.note}".strip())
    return names


def _is_provided(name: str) -> bool:
    """dnf also accepts other names of a package, such as vim for vim-enhanced."""
    if package_manager() != "dnf":
        return False
    return any(
        run_command(["rpm", "-q", *option, "--", name]).returncode == 0
        for option in ([], ["--whatprovides"])
    )


def _shown(names: set[str]) -> str:
    listed = sorted(names)
    more = len(listed) - MAX_SHOWN
    return " ".join(listed[:MAX_SHOWN]) + (f" (and {more} more)" if more > 0 else "")


def _changed(operation: str, packages: list[str]) -> Effect:
    install = operation == "install"
    manager = "dnf" if package_manager() == "dnf" else "apt"
    names = " ".join(packages)
    before = _installed()

    def check(result: str) -> None:
        now = _installed()
        if install:
            wrong = [name for name in packages if name not in now and not _is_provided(name)]
        else:
            wrong = [name for name in packages if name in now]
        if wrong:
            state = "not" if install else "still"
            raise ToolFailed(f"This is {state} installed: {', '.join(wrong)}.")

    def undo_now(backup: str | None) -> str:
        now = _installed()
        new, gone = now - before, before - now
        parts = []
        if new:
            asked = new.intersection(packages) or new
            others = f" ({_shown(new - asked)} came with it)" if new - asked else ""
            parts.append(f"run `sudo {manager} remove {_shown(asked)}`{others}")
        if gone:
            parts.append(f"run `sudo {manager} install {_shown(gone)}`")
        return ", and ".join(parts)

    return Effect(
        action=f"{operation} {', '.join(packages)} with {manager}",
        expected=(
            f"{', '.join(packages)} {'is' if len(packages) == 1 else 'are'} "
            f"{'' if install else 'no longer '}on the list of installed packages"
        ),
        undo=(
            f"run `sudo {manager} remove {names}`"
            if install
            else f"run `sudo {manager} install {names}`, with whatever else was removed"
        ),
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
