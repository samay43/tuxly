"""The interface every model backend implements."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import asdict, dataclass
from typing import Any, ClassVar

from ..tools import TOOLS, Approve


class BackendError(Exception):
    """The model could not answer. The message is written for the user."""


@dataclass(frozen=True)
class TextChunk:
    """A piece of text from the model, as it is written."""

    type: ClassVar[str] = "text"
    text: str


@dataclass(frozen=True)
class ToolStarted:
    """The model asked for a tool from the registry. `id` pairs it with its ToolEnded."""

    type: ClassVar[str] = "tool_start"
    id: str
    name: str
    label: str


@dataclass(frozen=True)
class ToolEnded:
    type: ClassVar[str] = "tool_end"
    id: str
    name: str
    label: str
    duration_ms: int
    is_error: bool


@dataclass(frozen=True)
class Done:
    """The answer is finished.

    `answer` is the whole final answer, without anything the model said between tools.
    """

    type: ClassVar[str] = "done"
    answer: str


@dataclass(frozen=True)
class Failed:
    """The answer could not be finished. The message is written for the user."""

    type: ClassVar[str] = "error"
    message: str


Event = TextChunk | ToolStarted | ToolEnded | Done | Failed


def event_to_dict(event: Event) -> dict[str, Any]:
    return {"type": event.type, **asdict(event)}


def tool_label(name: str, arguments: dict[str, Any]) -> str:
    tool = TOOLS.get(name)
    if tool is None:
        return name
    return tool.detail(arguments) or tool.progress


class Backend(ABC):
    """Connects one kind of model to the tool registry.

    A backend offers the model every tool in `tuxly_brain.tools.TOOLS` and runs them with
    `use_tool`, passing `approve` on. It contains no tool logic of its own.
    """

    async def ask(
        self, question: str, approve: Approve | None = None
    ) -> AsyncGenerator[Event, None]:
        """Yield events as they happen. The last one is always either Done or Failed.

        `approve` asks the user about each change. Without it, nothing can be changed.
        """
        try:
            async with aclosing(self._events(question, approve)) as events:
                async for event in events:
                    yield event
        except BackendError as error:
            yield Failed(str(error))

    @abstractmethod
    def _events(self, question: str, approve: Approve | None) -> AsyncGenerator[Event, None]:
        """Yield text and tool events, then Done. Raise BackendError if that isn't possible."""
