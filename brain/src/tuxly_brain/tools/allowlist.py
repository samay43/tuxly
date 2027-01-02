"""Loads allowlist.yaml and decides whether a command is on it. `run_command` asks before each one.

Nothing is looked for or filtered out: a command runs only if every one of its arguments is
accounted for by the list.
"""

import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

PLACEHOLDER = re.compile(r"<(\w+)>")
DEFAULT_TIMEOUT = 10

Words = tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class AllowedCommand:
    name: str
    description: str
    forms: tuple[str, ...]
    options: tuple[str, ...]
    before: tuple[str, ...]
    timeout: int
    newest_last: bool
    user_path: bool
    values: dict[str, str]

    def _compile(self, usage: str) -> Words:
        """Turn "-u <unit>" into one pattern for each argument."""
        return tuple(_pattern(word, self.values) for word in usage.split())

    @cached_property
    def _forms(self) -> list[Words]:
        return [self._compile(form) for form in self.forms]

    @cached_property
    def _options(self) -> list[Words]:
        # Longest first, so that "-b -1" is not read as "-b" and a stray "-1".
        return sorted((self._compile(option) for option in self.options), key=len, reverse=True)

    def allows(self, arguments: Sequence[str]) -> bool:
        return any(self._fits(form, arguments) for form in self._forms)

    def _fits(self, form: Words, arguments: Sequence[str]) -> bool:
        options = list(self._options)
        words = list(form)
        position = 0
        while position < len(arguments):
            rest = arguments[position:]
            option = next((option for option in options if _starts_with(rest, option)), None)
            if option is not None:
                options.remove(option)
                position += len(option)
            elif words and words[0].fullmatch(arguments[position]):
                words.pop(0)
                position += 1
            else:
                return False
        return not words

    def usage(self) -> str:
        lines = [f"{self.name} {form}".rstrip() for form in self.forms]
        text = " | ".join(lines)
        if self.options:
            text += f" (optional: {', '.join(self.options)})"
        return text


def _pattern(word: str, values: dict[str, str]) -> re.Pattern[str]:
    return re.compile(
        "".join(
            # Every second part is the name of a placeholder.
            f"(?:{values[part]})" if index % 2 else re.escape(part)
            for index, part in enumerate(PLACEHOLDER.split(word))
        ),
        # A file name can have a line break in it.
        re.DOTALL,
    )


def _starts_with(arguments: Sequence[str], words: Words) -> bool:
    return len(arguments) >= len(words) and all(
        word.fullmatch(argument) for word, argument in zip(words, arguments, strict=False)
    )


def parse_allowlist(text: str) -> dict[str, AllowedCommand]:
    data = yaml.safe_load(text)
    return {name: _command(name, entry, data["values"]) for name, entry in data["commands"].items()}


def _command(name: str, entry: dict[str, Any], values: dict[str, str]) -> AllowedCommand:
    known = {
        "description",
        "forms",
        "options",
        "before",
        "timeout",
        "newest_last",
        "user_path",
    }
    # A typing mistake must not quietly change what is allowed.
    if unknown := set(entry) - known:
        raise ValueError(f"{name}: unknown settings {sorted(unknown)}")
    command = AllowedCommand(
        name=name,
        description=entry["description"],
        forms=tuple(entry["forms"]),
        options=tuple(entry.get("options", ())),
        before=tuple(entry.get("before", ())),
        timeout=entry.get("timeout", DEFAULT_TIMEOUT),
        newest_last=entry.get("newest_last", False),
        user_path=entry.get("user_path", False),
        values=values,
    )
    # Compile everything now, so that a broken entry fails at startup.
    if not command._forms or any(not option for option in command._options):
        raise ValueError(f"{name}: needs at least one form, and no empty options")
    return command


_TEXT = files(__package__).joinpath("allowlist.yaml").read_text(encoding="utf-8")
ALLOWLIST = parse_allowlist(_TEXT)


@lru_cache(maxsize=1)
def _tool_commands(home: Path) -> list[tuple[Words, bool]]:
    """The commands of the other tools, and whether the last word can be there more than once."""
    data = yaml.safe_load(_TEXT)
    # Some tools use the real folder, if the home folder is a link.
    folder = "|".join(re.escape(str(path)) for path in (home, home.resolve()))
    values = {
        name: pattern.replace("<home>", f"(?:{folder})")
        for name, pattern in {**data["values"], **data["tools"]["values"]}.items()
    }
    return [
        (
            tuple(_pattern(word, values) for word in shlex.split(line.removesuffix("..."))),
            line.endswith("..."),
        )
        for line in data["tools"]["commands"]
    ]


def is_listed(argv: Sequence[str]) -> bool:
    """Is this whole command on the list, either for run_readonly or for another tool?"""
    command = ALLOWLIST.get(argv[0])
    if command is not None:
        before = len(command.before)
        if tuple(argv[1 : before + 1]) == command.before and command.allows(argv[before + 1 :]):
            return True
    for words, repeats in _tool_commands(Path.home()):
        if repeats:
            words += words[-1:] * (len(argv) - len(words))
        if len(words) == len(argv) and _starts_with(argv, words):
            return True
    return False
