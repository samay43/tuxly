"""What a tool is. Nothing here knows about any particular model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal


class ToolInputError(ValueError):
    """The model passed an argument the tool does not accept."""


class ToolFailed(Exception):
    """The tool could not do its job. The message says why."""


class ToolRefused(Exception):
    """The request is not allowed. The message is written so that the model can explain it."""


@dataclass(frozen=True)
class Label:
    """What the user reads about one use of a tool, while it runs and once it has worked."""

    running: str
    finished: str


@dataclass(frozen=True)
class Tool:
    """A read-only check that a model can ask for.

    `func` takes the arguments described by `input_schema` and returns text. It must validate
    them itself, because not every backend enforces the schema.

    `progress` tells the user what is happening, and `finished` what was done, once it worked.
    `detail` can replace both for one request. It sees the arguments before they are checked, so
    it returns None unless it recognises them.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    func: Callable[..., str]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None


@dataclass(frozen=True)
class Change:
    """One change to the system, ready to be shown to the user and then made.

    Everything here is written by Tuxly, not by the model, except `reason`. `make` runs only after
    the user has approved, and does exactly what `command` says. `details` is shown in full, for
    example the lines of a file that change. `cancel` stops `make` when the user stops the answer.
    """

    command: str
    explanation: str
    risk: Literal["low", "medium", "high"]
    needs_root: bool
    make: Callable[[], str]
    reason: str = ""
    details: str = ""
    cancel: Callable[[], None] = lambda: None


# Shows a change to the user and returns True only if they say yes.
Approve = Callable[[Change], Awaitable[bool]]


@dataclass(frozen=True)
class ChangeTool:
    """A tool that changes the system.

    `plan` checks the arguments and returns the change, without making it. It can't be run like a
    Tool: the only way to make the change is `use_tool`, which asks the user first. `finished` is
    only shown when the change was made.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    plan: Callable[..., Change]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
