"""Finds apps on Flathub, and installs or removes them for the user with Flatpak."""

import json
import re
import urllib.request
from typing import Any

from . import web
from .base import Change, ChangeTool, Effect, Tool, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, commands_change
from .runner import is_there, run_command, section

HOST = "flathub.org"
API = f"https://{HOST}/api/v2"
REPOSITORY = "https://dl.flathub.org/repo/"
REMOTE_FILE = f"{REPOSITORY}flathub.flatpakrepo"
APP_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+){2,6}")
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


def _line(value: Any) -> str:
    """Descriptions are written by others, so keep them short and on one line."""
    return " ".join(str(value or "unknown").split())[:100]


def search_flathub(query: str) -> str:
    if not isinstance(query, str) or not query.isprintable() or not 0 < len(query) <= MAX_SEARCH:
        raise ToolInputError("query must be the name of an app, such as discord")
    lines = [
        f"- {_line(hit.get('app_id'))}: {_line(hit.get('name'))} by "
        f"{_line(hit.get('developer_name'))}. {_line(hit.get('summary'))} "
        f"({'verified' if hit.get('verification_verified') is True else 'not verified'})"
        for hit in _search(query)[:MAX_RESULTS]
    ]
    return section(f"Apps on Flathub for {query!r}", "\n".join(lines) or "None found.")


def _verification(app_id: str) -> tuple[bool, str]:
    """Is this app published by its own developer, according to Flathub?"""
    # Flathub also answers "not verified" for apps that don't exist, but not here.
    web.get_json(f"{API}/appstream/{app_id}", HOST)
    reply = web.get_json(f"{API}/verification/{app_id}/status", HOST)
    if not isinstance(reply, dict) or reply.get("verified") is not True:
        return False, "NOT verified on Flathub: someone other than its developer may package it."
    owner = reply.get("website") or reply.get("login_name")
    return True, f"Verified on Flathub{f' as {_line(owner)}' if owner else ''}."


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
        return commands_change(
            [["flatpak", "uninstall", "--user", "--noninteractive", app_id]],
            f"Removes {app_id} for your user. Its settings and data stay in ~/.var/app/{app_id}.",
            "medium",
            reason,
        )
    if installed:
        raise ToolFailed(f"Nothing was changed: {app_id} is already installed.")
    remote = _remote_command()
    verified, status = _verification(app_id)
    explanation = f"Installs {app_id} from Flathub, only for your user. {status}"
    if remote:
        explanation += " It first adds Flathub as a source of apps for your user."
    return commands_change(
        [*remote, ["flatpak", "install", "--user", "--noninteractive", "flathub", app_id]],
        explanation,
        "low" if verified else "medium",
        reason,
        done="Installed. It can take a new login before it appears in the menu of apps.",
    )


def _user_apps() -> set[str]:
    result = run_command(["flatpak", "list", "--user", "--app", "--columns=application"])
    if result.returncode != 0:
        raise ToolFailed(f"The installed Flatpak apps can't be listed. {result.note}")
    return {line.strip() for line in result.stdout.splitlines()}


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
        if (app_id in _user_apps()) is not install:
            raise ToolFailed(f"{app_id} is {'not' if install else 'still'} installed.")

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


SEARCH = Tool(
    name="search_flathub",
    description=(
        "Search Flathub for desktop apps. Returns their IDs and whether each is verified, which "
        "means published by its own developer. Sends the search words to flathub.org."
    ),
    progress="searching Flathub",
    finished="searched Flathub",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": MAX_SEARCH}},
        "required": ["query"],
        "additionalProperties": False,
    },
    func=search_flathub,
)

TOOL = ChangeTool(
    name="flatpak_app",
    description=(
        "Install an app from Flathub for this user, or remove it. Needs no password. Get the ID "
        "from search_flathub, and prefer a verified app. The person sees whether it is verified, "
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
