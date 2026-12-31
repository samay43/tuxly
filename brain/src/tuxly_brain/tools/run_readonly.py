"""Runs one command from the allowlist."""

import json
import os
import re
from collections.abc import Sequence
from contextlib import suppress
from typing import Any

from .allowlist import ALLOWLIST
from .base import Label, Tool, ToolRefused
from .runner import run_command, section

MAX_ARGUMENTS = 12
# The list alone already refuses these. Naming them gives the model a clearer answer.
SHELL_SYNTAX = re.compile(r"[\s|&;<>$`*?\[\](){}!\\'\"~#]")


def _split(command: str, arguments: Sequence[str]) -> tuple[str, Sequence[str]]:
    """Accept a whole command as the name, such as "rpm -q firefox", as small models write it.

    This allows nothing more: the words are checked against the list just like separate ones.
    """
    if not isinstance(command, str) or not isinstance(arguments, list | tuple):
        return command, arguments
    words = command.split()
    if command.startswith("["):
        # Or as a list inside the text: ["rpm", "-q", "firefox"]
        with suppress(ValueError, RecursionError):
            words = json.loads(command)
        if not all(isinstance(word, str) for word in words):
            return command, arguments
    name, *words = words or [command]
    # Some also repeat the arguments in their own place.
    return name, [*words, *arguments] if words != list(arguments) else arguments


def _check(command: str, arguments: Sequence[str]) -> None:
    allowed = ALLOWLIST.get(command) if isinstance(command, str) else None
    if allowed is None:
        raise ToolRefused(
            f"{command!r:.80} is not on Tuxly's list of read-only commands. "
            f"The list has: {', '.join(ALLOWLIST)}."
        )
    if not isinstance(arguments, list | tuple) or not all(isinstance(w, str) for w in arguments):
        raise ToolRefused('arguments must be a list of words, such as ["status", "bluetooth"].')
    if len(arguments) > MAX_ARGUMENTS:
        raise ToolRefused(f"more than {MAX_ARGUMENTS} arguments.")
    for word in arguments:
        if SHELL_SYNTAX.search(word):
            raise ToolRefused(
                f"{word!r:.80} contains spaces or shell syntax. Tuxly runs one command at a time, "
                "without a shell, so pipes, redirects, wildcards and chained commands don't work."
            )
    if not allowed.allows(arguments):
        shown = " ".join([command, *arguments])
        raise ToolRefused(
            f"`{shown:.200}` is not on Tuxly's list of read-only commands. "
            f"For {command}, the list has: {allowed.usage()}"
        )


def run_readonly(command: str, arguments: Sequence[str] = ()) -> str:
    command, arguments = _split(command, arguments)
    _check(command, arguments)
    if os.geteuid() == 0:
        raise ToolRefused("Tuxly is running as root, and never runs these commands as root.")
    allowed = ALLOWLIST[command]
    result = run_command(
        [command, *allowed.before, *arguments],
        timeout=allowed.timeout,
        user_path=allowed.user_path,
    )
    title = " ".join([command, *arguments])
    return section(title, result.stdout, result.note, keep_end=allowed.newest_last)


def _detail(request: dict[str, Any]) -> Label | None:
    """Show the user the exact command, if it is one that will run."""
    command, arguments = _split(request.get("command"), request.get("arguments", []))
    try:
        _check(command, arguments)
    except ToolRefused:
        return None
    shown = " ".join([command, *arguments])
    return Label(f"running {shown}", f"ran {shown}")


def _description() -> str:
    # Commands with the same description, such as "Version only.", share a line.
    usages: dict[str, list[str]] = {}
    for command in ALLOWLIST.values():
        usages.setdefault(command.description, []).append(command.usage())
    commands = "\n".join(f"- {' | '.join(usage)}: {text}" for text, usage in usages.items())
    return (
        "Run one read-only command from a fixed list, for details the other tools don't cover. "
        "It runs without a shell and never as root. Anything not on the list is refused, "
        "including other options. A command that is not installed is reported as such, which is "
        "normal for the other distribution's package tools. Developer tools that are set up by a "
        "shell profile, such as nvm, may not be found.\n\n"
        f"Allowed, with alternatives separated by |:\n{commands}"
    )


TOOL = Tool(
    name="run_readonly",
    description=_description(),
    progress="asking for a command that is not allowed",
    finished="asked for a command that is not allowed",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "enum": list(ALLOWLIST),
            },
            "arguments": {
                "type": "array",
                "description": 'The arguments, one word each, e.g. ["status", "bluetooth"].',
                "items": {"type": "string"},
                "maxItems": MAX_ARGUMENTS,
                "default": [],
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    },
    func=run_readonly,
)
