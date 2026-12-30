"""Loads alternatives.yaml, the reviewed list of Linux alternatives to Windows apps."""

from dataclasses import dataclass
from importlib.resources import files
from typing import Any

import yaml

from .flathub import APP_ID
from .system_packages import PACKAGE
from .vendor_repositories import REPOSITORIES

# The longest line that is still easy to read, and leaves room in the context of a small model.
MAX_LINE = 120
IDS = {"flathub": APP_ID, "dnf": PACKAGE, "apt": PACKAGE}


@dataclass(frozen=True)
class Alternative:
    name: str
    difference: str
    same_app: bool = False
    flathub: str = ""
    verified: bool = False
    dnf: str = ""
    apt: str = ""
    vendor: str = ""


@dataclass(frozen=True)
class WindowsApp:
    category: str
    app: str
    aliases: tuple[str, ...] = ()
    browser: str = ""
    note: str = ""
    alternatives: tuple[Alternative, ...] = ()


class _Loader(yaml.SafeLoader):
    """Refuses a key that is there twice. YAML would silently drop the first one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        keys = [key.value for key, _ in node.value]
        if twice := sorted({key for key in keys if keys.count(key) > 1}):
            raise ValueError(f"line {node.start_mark.line + 1}: {', '.join(twice)} is there twice")
        return super().construct_mapping(node, deep)


def plain(name: str) -> str:
    """The form in which names are compared."""
    return " ".join(name.casefold().split())


def _text(where: str, entry: dict[str, Any], key: str, required: bool = False) -> None:
    value = entry.get(key)
    if value is None and key not in entry and not required:
        return
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"{where}: {key} must be a line of text")
    if len(value) > MAX_LINE:
        raise ValueError(f"{where}: {key} has {len(value)} characters, at most {MAX_LINE} fit")


def _named(position: str, entry: Any, key: str) -> str:
    """Where an entry is, for messages, with its name if it has one."""
    name = entry.get(key) if isinstance(entry, dict) else None
    return f"{position} ({name})" if name else position


def _mapping(where: str, entry: Any, known: set[str]) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: must have a name and other settings")
    # A typing mistake must not quietly leave something out.
    if unknown := {str(key) for key in entry} - known:
        raise ValueError(f"{where}: unknown settings {sorted(unknown)}")
    return entry


def _list(where: str, value: Any) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where} must be a list that isn't empty")
    return value


def _alternative(where: str, entry: Any) -> Alternative:
    where = _named(where, entry, "name")
    entry = _mapping(where, entry, {*Alternative.__dataclass_fields__})
    _text(where, entry, "name", required=True)
    _text(where, entry, "difference", required=True)
    for key, pattern in IDS.items():
        if key in entry and not (isinstance(entry[key], str) and pattern.fullmatch(entry[key])):
            raise ValueError(f"{where}: {key} is not a valid ID: {entry[key]!r}")
    if not any(key in entry for key in IDS):
        raise ValueError(f"{where}: needs an ID in at least one of: {', '.join(IDS)}")
    if "vendor" in entry and entry["vendor"] not in list(REPOSITORIES):
        raise ValueError(f"{where}: vendor must be one of: {', '.join(REPOSITORIES)}")
    for key in ("same_app", "verified"):
        if key in entry and not isinstance(entry[key], bool):
            raise ValueError(f"{where}: {key} must be true or false")
    if ("verified" in entry) != ("flathub" in entry):
        raise ValueError(f"{where}: flathub and verified belong together")
    return Alternative(**entry)


def _app(category: str, number: int, entry: Any) -> WindowsApp:
    where = _named(f"{category}, app {number}", entry, "app")
    known = {*WindowsApp.__dataclass_fields__} - {"category"}
    entry = dict(_mapping(where, entry, known))
    _text(where, entry, "app", required=True)
    for key in ("browser", "note"):
        _text(where, entry, key)
    if "aliases" in entry:
        for alias in _list(f"{where}: aliases", entry["aliases"]):
            _text(where, {"an alias": alias}, "an alias", required=True)
        entry["aliases"] = tuple(entry["aliases"])
    if "alternatives" in entry:
        alternatives = tuple(
            _alternative(f"{where}, alternative {position}", alternative)
            for position, alternative in enumerate(
                _list(f"{where}: alternatives", entry["alternatives"]), 1
            )
        )
        names = [plain(alternative.name) for alternative in alternatives]
        if twice := [item.name for item in alternatives if names.count(plain(item.name)) > 1]:
            raise ValueError(f"{where}: {twice[0]} is there twice")
        entry["alternatives"] = alternatives
    elif not ("browser" in entry or "note" in entry):
        raise ValueError(f"{where}: needs alternatives, or a browser or note line")
    return WindowsApp(category=category, **entry)


def parse_alternatives(text: str) -> tuple[WindowsApp, ...]:
    """Read the list. Raises ValueError with the name of the first entry that is wrong."""
    try:
        data = yaml.load(text, _Loader)
    except yaml.YAMLError as error:
        raise ValueError(f"the list is not valid YAML: {error}") from None
    except RecursionError:
        raise ValueError("the list has too many levels") from None
    if not isinstance(data, dict) or not data:
        raise ValueError("the list must have categories with apps in them")
    apps = tuple(
        _app(str(category), number, entry)
        for category, entries in data.items()
        for number, entry in enumerate(_list(f"{category}: the category", entries), 1)
    )
    names: dict[str, str] = {}
    for app in apps:
        for name in (app.app, *app.aliases):
            if other := names.get(plain(name)):
                raise ValueError(f"{app.category} ({app.app}): {name} is already used by {other}")
            names[plain(name)] = app.app
    return apps


def load_alternatives() -> tuple[WindowsApp, ...]:
    source = files(__package__).joinpath("alternatives.yaml")
    return parse_alternatives(source.read_text(encoding="utf-8"))
