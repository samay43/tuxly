"""What a tool is. Nothing here knows about any particular model."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class ToolInputError(ValueError):
    """The model passed an argument the tool does not accept."""


class ToolFailed(Exception):
    """The tool could not do its job. The message says why."""


class ToolRefused(Exception):
    """The request is not allowed. The message is written so that the model can explain it."""


@dataclass(frozen=True)
class Tool:
    """A read-only check that a model can ask for.

    `func` takes the arguments described by `input_schema` and returns text. It must validate
    them itself, because not every backend enforces the schema.

    `progress` tells the user what is happening. `detail` can replace it for one request. It sees
    the arguments before they are checked, so it returns None unless it recognises them.
    """

    name: str
    description: str
    progress: str
    input_schema: dict[str, Any]
    func: Callable[..., str]
    detail: Callable[[dict[str, Any]], str | None] = lambda arguments: None


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
