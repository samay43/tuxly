"""The interface every model backend implements."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from dataclasses import dataclass


class BackendError(Exception):
    """The model could not answer. The message is written for the user."""


@dataclass(frozen=True)
class ToolStarted:
    """The model asked for a tool from the registry."""

    name: str


@dataclass(frozen=True)
class Answer:
    """The finished answer."""

    text: str


Event = ToolStarted | Answer


class Backend(ABC):
    """Connects one kind of model to the tool registry.

    A backend offers the model every tool in `tuxly_brain.tools.TOOLS` and runs them with
    `run_tool`. It contains no tool logic of its own.
    """

    @abstractmethod
    def ask(self, question: str) -> AsyncGenerator[Event, None]:
        """Yield a ToolStarted for each tool used, then one Answer. Raises BackendError."""
