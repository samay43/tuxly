"""Looks for apps on Flathub, and installs or removes them for the user with Flatpak."""

import json
import platform
import re
import urllib.request
from dataclasses import replace
from typing import Any

from . import web
from .base import (
    Change,
    ChangeTool,
    Effect,
    NotConfirmed,
    ToolFailed,
    ToolInputError,
    ToolRefused,
)
from .changing import REASON, commands_change
from .runner import is_there, run_command, section
from .scan import human_size

HOST = "flathub.org"
API = f"https://{HOST}/api/v2"
REPOSITORY = "https://dl.flathub.org/repo/"
REMOTE_FILE = f"{REPOSITORY}flathub.flatpakrepo"
APP_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+){2,6}")
# A version, an address or a runtime such as org.gnome.Platform/x86_64/50. It has no spaces.
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+~:/@_-]{0,79}")
OPERATIONS = ("install", "remove")
MAX_SEARCH = 60
MAX_RESULTS = 8


def _search(query: str) -> list[dict[str, Any]]:
    request = urllib.request.Request(
        f"{API}/search",
        data=json.dumps({"query": query}).encode(),
        headers={"Content-Type": "application/json"},
    )
    reply = web.get_json(request, HOST)
    hits = reply.get("hits") if isinstance(reply, dict) else None
    if not isinstance(hits, list):
        raise ToolFailed("Flathub gave no clear answer.")
    return [hit for hit in hits if isinstance(hit, dict)]


def one_line(value: Any) -> str:
    """Descriptions are written by others, so keep them short, plain and on one line."""
    text = "".join(char if char.isprintable() else " " for char in str(value or "unknown"))
    return " ".join(text.split())[:100]


def search_flathub(query: str) -> str:
    if not isinstance(query, str) or not query.isprintable() or not 0 < len(query) <= MAX_SEARCH:
        raise ToolInputError("query must be the name of an app, such as discord")
    lines = [
        f"- {hit['app_id']}: {one_line(hit.get('name'))} by "
        f"{one_line(hit.get('developer_name'))}. {one_line(hit.get('summary'))} "
        f"({'verified' if hit.get('verification_verified') is True else 'not verified'})"
        for hit in _search(query)
        if APP_ID.fullmatch(str(hit.get("app_id")))
    ][:MAX_RESULTS]
    return section("Apps on Flathub, for flatpak_app", "\n".join(lines) or "None found.")


def _word(value: Any) -> str:
    """Something from Flathub inside a sentence of Tuxly's. It can't be a sentence itself."""
    return value if isinstance(value, str) and WORD.fullmatch(value) else "unknown"


def _size(value: Any) -> str:
    return human_size(value) if isinstance(value, int) and value > 0 else "an unknown size"


def about(app_id: str) -> str:
    """The version and size of an app. Raises ToolFailed if there is no such app."""
    entry = web.get_json(f"{API}/appstream/{app_id}", HOST)
    releases = entry.get("releases") if isinstance(entry, dict) else None
    newest = releases[0] if isinstance(releases, list) and releases else None
    version = _word(newest.get("version") if isinstance(newest, dict) else None)
    try:
        summary = web.get_json(f"{API}/summary/{app_id}", HOST)
    except ToolFailed:
        summary = None
    if not isinstance(summary, dict) or "download_size" not in summary:
        return f"Version: {version}. Flathub did not say how big it is."
    arches = summary.get("arches")
    if isinstance(arches, list) and platform.machine() not in arches:
        raise ToolFailed(f"{app_id} is not available for this kind of processor.")
    text = (
        f"Version: {version}. Download: {_size(summary['download_size'])}. "
        f"Size once installed: {_size(summary.get('installed_size'))}."
    )
    metadata = summary.get("metadata")
    if isinstance(metadata, dict) and metadata.get("runtime"):
        text += (
            f" It also needs {_word(metadata['runtime'])}, which is shared between apps. "
            f"If that isn't there yet, it takes {_size(metadata.get('runtimeInstalledSize'))} more."
        )
    return text


def verification(app_id: str) -> tuple[bool, str]:
    """Is this app published by its own developer, according to Flathub? Also says how big it is."""
    # Flathub also answers "not verified" for apps that don't exist, but this doesn't.
    size = about(app_id)
    reply = web.get_json(f"{API}/verification/{app_id}/status", HOST)
    if not isinstance(reply, dict) or reply.get("verified") is not True:
        return False, (
            f"NOT verified on Flathub: someone other than its developer may package it. {size}"
        )
    owner = reply.get("website") or reply.get("login_name")
    return True, f"Verified on Flathub{f' as {_word(owner)}' if owner else ''}. {size}"


def _remote_command() -> list[list[str]]:
    """The command that sets up Flathub for this user, if that is still needed."""
    result = run_command(["flatpak", "remotes", "--user", "--columns=name,url"])
    if result.returncode != 0:
        raise ToolFailed(f"Nothing was changed. {result.note}")
    for line in result.stdout.splitlines():
        name, _, url = line.partition("\t")
        if name.strip() == "flathub":
            if url.strip() != REPOSITORY:
                raise ToolRefused(f"the source called flathub points to {url.strip()} instead.")
            return []
    return [["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", REMOTE_FILE]]


def flatpak_app(operation: str, app_id: str, reason: str) -> Change:
    if operation not in OPERATIONS:
        raise ToolInputError(f"operation must be one of: {', '.join(OPERATIONS)}")
    if not isinstance(app_id, str) or len(app_id) > 255 or not APP_ID.fullmatch(app_id):
        raise ToolInputError("app_id must be an ID such as com.discordapp.Discord")
    installed = run_command(["flatpak", "info", "--user", app_id]).returncode == 0
    if operation == "remove":
        if not installed:
            raise ToolFailed(
                f"Nothing was changed: {app_id} is not installed for this user. If it is installed "
                "for the whole system, the software centre can remove it."
            )
        change = commands_change(
            [["flatpak", "uninstall", "--user", "--noninteractive", app_id]],
            f"Removes {app_id} for your user. Its settings and data stay in ~/.var/app/{app_id}.",
            "medium",
            reason,
        )
        return _confirmed(change, operation, app_id)
    if installed:
        raise ToolFailed(f"Nothing was changed: {app_id} is already installed.")
    remote = _remote_command()
    verified, status = verification(app_id)
    explanation = f"Installs {app_id} from Flathub, only for your user. {status}"
    if remote:
        explanation += " It first adds Flathub as a source of apps for your user."
    change = commands_change(
        [*remote, ["flatpak", "install", "--user", "--noninteractive", "flathub", app_id]],
        explanation,
        "low" if verified else "medium",
        reason,
        done="Installed. It can take a new login before it appears in the menu of apps.",
    )
    return _confirmed(change, operation, app_id)


def _confirmed(change: Change, operation: str, app_id: str) -> Change:
    """The same change, which also looks afterwards whether it worked."""

    def make() -> str:
        result = change.make()
        try:
            _check(operation, app_id)
        except NotConfirmed as error:
            raise NotConfirmed(f"Flatpak reported no error, but {error}") from None
        except ToolFailed as error:
            return f"NOT CHECKED: Flatpak reported no error, but {error}"
        state = "installed" if operation == "install" else "no longer installed"
        return f"Checked: {app_id} is {state}.\n{result}"

    return replace(change, make=make)


def _user_apps() -> set[str]:
    result = run_command(["flatpak", "list", "--user", "--app", "--columns=application"])
    if result.returncode != 0:
        raise ToolFailed(f"The installed Flatpak apps can't be listed. {result.note}")
    return {line.strip() for line in result.stdout.splitlines()}


def _check(operation: str, app_id: str) -> None:
    install = operation == "install"
    if (app_id in _user_apps()) is not install:
        raise NotConfirmed(f"{app_id} is {'not' if install else 'still'} installed.")


def _has_flathub() -> bool:
    result = run_command(["flatpak", "remotes", "--user", "--columns=name"])
    return "flathub" in result.stdout.split()


def _changed(operation: str, app_id: str) -> Effect:
    install = operation == "install"
    has_flatpak = is_there("flatpak")
    had_flathub = has_flatpak and _has_flathub()
    had_app = has_flatpak and app_id in _user_apps()
    to_remove = f"`flatpak uninstall --user {app_id}`"
    to_install = f"`flatpak install --user flathub {app_id}`"

    def check(result: str) -> None:
        _check(operation, app_id)

    def undo_now(old_version: str | None) -> str:
        commands = []
        if (app_id in _user_apps()) is not had_app:
            commands.append(to_install if had_app else to_remove)
        if not had_flathub and _has_flathub():
            commands.append("`flatpak remote-delete --user flathub`")
        return f"run {', then '.join(commands)}" if commands else ""

    return Effect(
        action=f"{operation} the Flatpak app {app_id}",
        expected=f"{app_id} is {'' if install else 'no longer '}installed for your user",
        undo=f"run {to_remove if install else to_install}",
        check=check,
        undo_now=undo_now,
        problem="" if has_flatpak else "Flatpak is not installed.",
    )


TOOL = ChangeTool(
    name="flatpak_app",
    description=(
        "Install an app from Flathub for this user, or remove it. Needs no password. Get the ID "
        "from find_software, and prefer a verified app. The person sees whether it is verified, "
        "and it happens only if they say yes."
    ),
    progress="preparing a change to a Flatpak app",
    finished="changed a Flatpak app",
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(OPERATIONS)},
            "app_id": {"type": "string", "description": "For example com.discordapp.Discord."},
            "reason": REASON,
        },
        "required": ["operation", "app_id", "reason"],
        "additionalProperties": False,
    },
    plan=flatpak_app,
    effect=_changed,
)
