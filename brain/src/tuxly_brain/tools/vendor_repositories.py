"""Adds a software vendor's own repository, from a short reviewed list."""

from pathlib import Path

from .base import Change, ChangeTool, Effect, ToolFailed, ToolRefused
from .changing import REASON, check_reason
from .root_helper import ask_helper
from .system_packages import package_manager

# Only what is shown to the user. The helper has its own copy, which is the one that counts, and
# a test checks that the two are the same.
REPOSITORIES = {
    "vscode": {
        "title": "Microsoft's repository for Visual Studio Code",
        "package": "code",
        "key_url": "https://packages.microsoft.com/keys/microsoft.asc",
        "fingerprint": "BC528686B50D79E339D3721CEB3E94ADBE1229CF",
        "dnf": (
            "https://packages.microsoft.com/yumrepos/vscode",
            "/etc/yum.repos.d/vscode.repo",
            "/etc/pki/rpm-gpg/RPM-GPG-KEY-microsoft",
        ),
        "apt-get": (
            "https://packages.microsoft.com/repos/code",
            "/etc/apt/sources.list.d/vscode.sources",
            "/usr/share/keyrings/microsoft.gpg",
        ),
    },
    "chrome": {
        "title": "Google's repository for Google Chrome",
        "package": "google-chrome-stable",
        "key_url": "https://dl.google.com/linux/linux_signing_key.pub",
        "fingerprint": "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796",
        "dnf": (
            "https://dl.google.com/linux/chrome/rpm/stable/$basearch",
            "/etc/yum.repos.d/google-chrome.repo",
            "/etc/pki/rpm-gpg/RPM-GPG-KEY-google",
        ),
        "apt-get": (
            "https://dl.google.com/linux/chrome/deb/",
            "/etc/apt/sources.list.d/google-chrome.sources",
            "/usr/share/keyrings/google-chrome.gpg",
        ),
    },
}
# What dnf calls these repositories, also in the files that the vendors hand out themselves.
DNF_IDS = {"vscode": "code", "chrome": "google-chrome"}


def is_from_vendor(name: str, source: str) -> bool:
    """Is this source of a package, as dnf or apt names it, the vendor's own repository?"""
    if package_manager() == "dnf":
        return source == DNF_IDS[name]
    # "https://packages.microsoft.com/repos/code stable/main amd64"
    address = REPOSITORIES[name]["apt-get"][0]
    return source.split(" ")[0].rstrip("/") == address.rstrip("/")


def add_vendor_repository(name: str, reason: str) -> Change:
    if not isinstance(name, str) or name not in REPOSITORIES:
        raise ToolRefused(
            f"this repository is not on the reviewed list. Allowed: {', '.join(REPOSITORIES)}."
        )
    repository = REPOSITORIES[name]
    url, path, key_path = repository[package_manager()]
    command = f"add the repository {url}"
    if package_manager() == "apt-get":
        command += " && apt-get update"
    fingerprint = repository["fingerprint"]
    grouped = " ".join(fingerprint[i : i + 4] for i in range(0, len(fingerprint), 4))

    def make() -> str:
        message = ask_helper("add_repository", name=name).message
        return (
            f"{message}\nNow the package {repository['package']} can be installed with "
            f"system_packages. To undo this, delete {path}."
        )

    return Change(
        command=command,
        explanation=(
            f"Adds {repository['title']}. Software from it is then installed and updated like the "
            "rest of the system. This means trusting the vendor with every future update."
        ),
        risk="medium",
        needs_root=True,
        make=make,
        reason=check_reason(reason),
        log_details=True,
        details=(
            f"Repository file: {path}\n"
            f"Signing key:     {key_path}\n"
            f"Key comes from:  {repository['key_url']}\n"
            f"Fingerprint:     {grouped}\n"
            "The key is only accepted if it has this fingerprint."
        ),
    )


def _added(name: str) -> Effect:
    url, path, key_path = REPOSITORIES[name][package_manager()]
    new = [file for file in (path, key_path) if not Path(file).exists()]

    def check(result: str) -> None:
        try:
            content, key = Path(path).read_text("utf-8"), Path(key_path).read_bytes()
        except (OSError, UnicodeDecodeError) as error:
            raise ToolFailed(f"The files of the repository can't be read: {error}") from None
        if url not in content or not key:
            raise ToolFailed(f"{path} or its signing key doesn't have the expected content.")

    def undo_now(old_version: str | None) -> str:
        there = [file for file in new if Path(file).exists()]
        return f"run `sudo rm {' '.join(there)}`" if there else ""

    return Effect(
        action=f"add {REPOSITORIES[name]['title']}",
        expected=f"{path} points to {url}, and its signing key is there",
        undo=f"run `sudo rm {' '.join(new)}`" if new else "not needed, because it was there before",
        check=check,
        undo_now=undo_now,
    )


TOOL = ChangeTool(
    name="add_vendor_repository",
    description=(
        "Add a vendor's official repository, so that its software can be installed and updated: "
        "vscode for Visual Studio Code, chrome for Google Chrome. Check first whether the program "
        "is already installed. No other repositories can be added."
    ),
    progress="preparing to add a software repository",
    finished="added a software repository",
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "enum": list(REPOSITORIES)},
            "reason": REASON,
        },
        "required": ["name", "reason"],
        "additionalProperties": False,
    },
    plan=add_vendor_repository,
    effect=_added,
)
