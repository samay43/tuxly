"""Finds a Windows app in alternatives.yaml, and what the list says to use instead.

It only reads that list. Installing goes through `system_packages` and `flatpak_app`, like for any
other software.
"""

import re
from difflib import get_close_matches
from functools import cache
from typing import Any

from .alternatives import Alternative, WindowsApp, load_alternatives, plain
from .base import Label, Tool, ToolInputError
from .runner import section
from .vendor_repositories import REPOSITORIES

MAX_NAME = 60
MAX_SIMILAR = 3
# Words that many apps have in their names. They don't say which one is meant.
EVERYDAY = set(
    "& access adobe after app apple apps backup browser cc center classic client cloud code "
    "connection desktop download drive editor effects elements epic everything file files for "
    "free game games google history launcher link mail management manager media microsoft ms "
    "music online oracle pass phone photo photos player pro reader remote restore search server "
    "store studio system task tool tools video viewer web windows workplace "
    "workstation your".split()
)
INSTALL = (
    "If they haven't chosen one yet, explain the differences and let them choose. Install it with "
    "system_packages and the package of this distribution, or with flatpak_app and the Flathub ID. "
    "Don't guess other names."
)
VENDOR = "Where it says add_vendor_repository, use that first, because it is the safer source. "


@cache
def _names() -> dict[str, WindowsApp]:
    return {plain(name): app for app in load_alternatives() for name in (app.app, *app.aliases)}


def _find(name: str) -> WindowsApp | None:
    """The app with this name, also with a version behind it, such as "Photoshop 2024"."""
    name = re.sub(r"^ms ", "microsoft ", plain(name))
    return _names().get(name) or _names().get(re.sub(r" v?\d[\d.]*$", "", name))


def _telling(name: str) -> str:
    """The words of a name that say which app it is, without versions."""
    return " ".join(word for word in name.split() if word not in EVERYDAY and not word.isdigit())


def _similar(name: str) -> list[str]:
    """Listed apps that could be meant. Only for asking back, because they can be different ones."""
    name = plain(name)
    # With all words, only for typing mistakes in a name such as Task Manager.
    found = get_close_matches(name, _names(), n=MAX_SIMILAR, cutoff=0.85)
    if telling := _telling(name):
        short = {known: _telling(known) for known in _names()}
        close = get_close_matches(telling, set(short.values()), n=MAX_SIMILAR, cutoff=0.75)
        words = set(telling.split())
        found += [known for known in short if short[known] in close]
        found += [known for known in short if words & set(short[known].split())]
    return list(dict.fromkeys(_names()[known].app for known in found))[:MAX_SIMILAR]


def _describe(number: int, item: Alternative) -> str:
    sources = []
    if item.dnf and item.dnf == item.apt:
        sources.append(f"Fedora and Ubuntu package {item.dnf}")
    else:
        sources += [f"Fedora package {item.dnf}"] if item.dnf else []
        sources += [f"Ubuntu package {item.apt}"] if item.apt else []
    if item.flathub:
        verified = "verified" if item.verified else "NOT verified: its developer doesn't publish it"
        sources.append(f"Flathub ID {item.flathub} ({verified})")
    if item.vendor:
        package = REPOSITORIES[item.vendor]["package"]
        sources.insert(0, f"add_vendor_repository {item.vendor}, then system_packages {package}")
    same = " (the same app)" if item.same_app else ""
    return f"{number}. {item.name}{same}: {item.difference}\n   {'; '.join(sources)}"


def find_alternative(app: str) -> str:
    if not isinstance(app, str) or not app.isprintable() or not 0 < len(app.strip()) <= MAX_NAME:
        raise ToolInputError("app must be the name of one Windows app, such as Photoshop")
    found = _find(app)
    if found is None:
        text = f"{app.strip()!r} is not in the list. Say so."
        if similar := _similar(app):
            text += f" The list has {', '.join(similar)}, if they meant that."
        return section(
            "Not in the list",
            f"{text} If you suggest something else, say that it isn't from Tuxly's reviewed list.",
        )
    lines = [
        *([f"In a browser: {found.browser}"] if found.browser else []),
        *([f"Note: {found.note}"] if found.note else []),
        *(_describe(number, item) for number, item in enumerate(found.alternatives, 1)),
        "The list has nothing to install for this."
        if not found.alternatives
        else (VENDOR if any(item.vendor for item in found.alternatives) else "") + INSTALL,
    ]
    return section(f"Instead of {found.app} on Linux", "\n".join(lines))


def _detail(arguments: dict[str, Any]) -> Label | None:
    name = arguments.get("app")
    found = _find(name) if isinstance(name, str) else None
    if found is None:
        return None
    return Label(
        f"looking up alternatives to {found.app}", f"looked up alternatives to {found.app}"
    )


TOOL = Tool(
    name="find_alternative",
    description="Linux alternatives to a Windows app, from a reviewed list.",
    progress="looking up a Windows app in the list of alternatives",
    finished="looked in the list of alternatives",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {"app": {"type": "string"}},
        "required": ["app"],
        "additionalProperties": False,
    },
    func=find_alternative,
)
