"""What a tool is. Nothing here knows about any particular model."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class ToolInputError(ValueError):
    """The model passed an argument the tool does not accept."""


@dataclass(frozen=True)
class Tool:
    """A read-only check that a model can ask for.

    `func` takes the arguments described by `input_schema` and returns text. It must validate
    them itself, because not every backend enforces the schema.
    """

    name: str
    description: str
    progress: str
    input_schema: dict[str, Any]
    func: Callable[..., str]


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
