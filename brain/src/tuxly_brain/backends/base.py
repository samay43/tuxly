"""The interface every model backend implements."""

import asyncio
import secrets
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing, nullcontext
from dataclasses import asdict, dataclass, field, replace
from typing import Any, ClassVar, Literal

from ..prompts import DEFAULT_MODE, Mode, load_system_prompt
from ..tools import TOOLS, Approve, ChangeTool, Label, Report, ToolResult, use_tool
from ..tools.memory_store import notes_stay_offline
from ..tools.named_folders import messages_of_the_person
from .conversation import MAX_HISTORY, Conversation, ModelUsed, Turn, Usage

# Why there is no answer: the model can't be reached, the user has to log in, their API key doesn't
# work, something is wrong inside Tuxly, or anything else.
ErrorKind = Literal["offline", "login", "key", "internal", "other"]

OFFLINE_HINT = (
    "Could not reach the online model, which needs an internet connection. "
    "If the offline model is set up on this computer, start Tuxly with --offline to use it."
)

NOTICE_OPEN = (
    "Nothing was sent. First, Tuxly has to tell you what is sent to the online model, and what "
    "that costs. Confirm this in the window, then ask again. If you don't see it, close Tuxly and "
    "open it again."
)


class BackendError(Exception):
    """The model could not answer. The message is written for the user."""

    def __init__(self, message: str, kind: ErrorKind = "other") -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind


@dataclass(frozen=True)
class ModelChosen:
    """Which model answers now. What came before it in this answer doesn't count any more.

    `text` is for the user, and is empty if there is nothing to say about it.
    """

    type: ClassVar[str] = "model"
    model: ModelUsed
    text: str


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
    """`label` says what was done if the tool worked, and otherwise what it was trying to do."""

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
    kind: ErrorKind = "other"


@dataclass(frozen=True)
class Fact:
    label: str
    text: str


@dataclass(frozen=True)
class Notice:
    """What the user has to know before anything is sent, such as that it costs money.

    The ID makes sure that they confirm this text, and not an older one.
    """

    title: str
    facts: tuple[Fact, ...]
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))


Event = ModelChosen | TextChunk | ToolStarted | ToolEnded | Done | Failed


def event_to_dict(event: Event) -> dict[str, Any]:
    message = {"type": event.type, **asdict(event)}
    if isinstance(event, ToolStarted | ToolEnded):
        # Worked out here, so that no backend has to know which tools change something.
        message["makes_changes"] = isinstance(TOOLS.get(event.name), ChangeTool)
    return message


def tool_label(name: str, arguments: dict[str, Any]) -> Label:
    tool = TOOLS.get(name)
    if tool is None:
        return Label(name, name)
    if not isinstance(arguments, dict):
        return Label(tool.progress, tool.finished)
    return tool.detail(arguments) or Label(tool.progress, tool.finished)


# For a change that was stopped while it waited for another one.
NOT_STARTED = ToolResult("Stopped before it was started. Nothing was changed.", is_error=True)

# Runs a tool by name with the arguments the model chose.
RunTool = Callable[[str, dict[str, Any]], Awaitable[ToolResult]]


@dataclass(frozen=True)
class Request:
    """Everything a backend needs to get one answer from its model.

    `prompt` is the question, with the conversation before it if there is one. `run_tool` is the
    only way to run a tool: it asks for approval and remembers the result for follow-ups.
    A backend that costs money per request calls `record_usage` after each one.
    """

    prompt: str
    system_prompt: str
    run_tool: RunTool
    record_usage: Callable[[Usage], None] = lambda usage: None


def _files_read(files: list[str]) -> str:
    """What Tuxly itself adds to an answer. The model could forget a file, or make one up."""
    if not files:
        return ""
    lines = "\n".join(f"- `{file}`" for file in dict.fromkeys(files))
    return f"\n\nFiles that Tuxly read for this answer:\n\n{lines}"


def _remembering(
    turn: Turn,
    approve: Approve | None,
    report: Report | None,
    messages: list[str],
    files_read: list[str],
) -> RunTool:
    # The model can ask for several changes at once. Each one is prepared only after the one before
    # it is over, because that can change what it would do, and what the user should be shown.
    # A plan counts as one change here, with all of its steps.
    one_change = asyncio.Lock()

    async def run(name: str, arguments: dict[str, Any]) -> ToolResult:
        alone = one_change if isinstance(TOOLS.get(name), ChangeTool) else nullcontext()
        started = False
        try:
            async with alone:
                started = True
                with (
                    messages_of_the_person(messages),
                    notes_stay_offline(turn.used == "offline_only"),
                ):
                    result = await use_tool(name, arguments, approve, report)
            files_read.extend(result.files_read)
            turn.record(name, arguments, result)
        except asyncio.CancelledError:
            turn.record(name, arguments, None if started else NOT_STARTED)
            raise
        return result

    return run


class Backend(ABC):
    """Connects one kind of model to the tool registry.

    A backend offers the model every tool in `tuxly_brain.tools.TOOLS` and runs them with
    `request.run_tool`. It contains no tool logic of its own, and remembers nothing.
    """

    # Until this is None, no question gets to the model. It is never stored, so the user is told
    # again after each start, and with that also whenever the key or the model is another one.
    notice: Notice | None = None
    # Where an online model is, to find out whether it can be reached.
    address: str | None = None
    # While this is true, the user can't be promised that nothing goes online.
    answering_online = False

    def confirm(self, notice_id: str) -> None:
        """The user has understood the notice with this ID."""
        if self.notice is not None and self.notice.id == notice_id:
            self.notice = None

    async def model_in_use(self) -> ModelUsed:
        """What would answer a question now. Can take some seconds to find out."""
        return "online"

    def history_limit(self, question: str) -> int:
        """How many characters of the earlier conversation fit in front of this question."""
        return MAX_HISTORY

    def remembered(self, answer: str) -> str:
        """What the conversation keeps of an answer: only what the model itself wrote."""
        return answer

    async def ask(
        self,
        question: str,
        approve: Approve | None = None,
        conversation: Conversation | None = None,
        report: Report | None = None,
        mode: Mode = DEFAULT_MODE,
        used: ModelUsed = "online",
    ) -> AsyncGenerator[Event, None]:
        """Yield events as they happen. The last one is always either Done or Failed.

        `approve` asks the user about each change. Without it, nothing can be changed.
        With `conversation`, the model sees what was said before, and this is added to it.
        `report` hears how each approved change ended, and about each step of a plan. These aren't
        events, because a step has to be shown before the question about it, and events can arrive
        after that. `mode` only changes how the answer is written. `used` decides which earlier
        messages and notes this model may see, and who may see this one later.
        """
        if self.notice is not None:
            yield Failed(NOTICE_OPEN)
            return
        if conversation is None:
            turn, prompt = Turn(question, used=used), question
        else:
            turn, prompt = conversation.start_turn(question, self.history_limit(question), used)
        turns = [turn] if conversation is None else conversation.known_to(used)
        files_read: list[str] = []
        request = Request(
            prompt=prompt,
            system_prompt=load_system_prompt(chat=conversation is not None, mode=mode),
            run_tool=_remembering(
                turn, approve, report, [turn.question for turn in turns], files_read
            ),
            record_usage=turn.usage.append,
        )
        try:
            async with aclosing(self._events(request)) as events:
                async for event in events:
                    if isinstance(event, Done):
                        turn.answer = self.remembered(event.answer)
                        if added := _files_read(files_read):
                            yield TextChunk(added)
                            event = replace(event, answer=event.answer + added)
                    yield event
        except BackendError as error:
            yield Failed(str(error), error.kind)

    @abstractmethod
    def _events(self, request: Request) -> AsyncGenerator[Event, None]:
        """Yield text and tool events, then Done. Raise BackendError if that isn't possible."""
