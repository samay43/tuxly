"""Saves the chats of the window while they happen, and brings them back.

What is saved is what the window was sent, so a reopened chat looks the same: questions, answers,
which tools ran, and the requests for approval with what came of them. Not saved: what the tools
returned and which arguments the model gave them, because that can be whole files and logs.
"""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from typing import Any, TypeVar

from .backends.conversation import MAX_TURNS, Conversation, Turn
from .chat_events import readable
from .chat_store import ChatDeletedError, ChatStore, HistoryError, SavedChat, SavedTurn
from .tools import ToolResult
from .tools.redact import redact

ENDS = {"done", "error", "stopped"}
# IDs that connect events with each other.
NOT_REDACTED = {"type", "id", "plan"}
MAX_TITLE = 80
NOT_READ = (
    "Tuxly can't read what was said before in this chat, so it didn't answer. Try again, or start "
    "a new chat."
)
UNEXPECTED = "Something went wrong inside Tuxly while saving this chat."

logger = logging.getLogger(__name__)

Result = TypeVar("Result")


async def _finished(future: Future[Result]) -> Result:
    """Wait for the thread. Being cancelled here must not cancel what it was asked to do."""
    return await asyncio.shield(asyncio.wrap_future(future))


def _clean(text: str) -> str:
    """Without secrets, and without halves of characters, which can't be saved."""
    return redact(text).encode(errors="replace").decode()


def _clean_event(value: Any) -> Any:
    if isinstance(value, str):
        return _clean(value)
    if isinstance(value, list):
        return [_clean_event(item) for item in value]
    if isinstance(value, dict):
        return {
            key: item if key in NOT_REDACTED and isinstance(item, str) else _clean_event(item)
            for key, item in value.items()
        }
    return value


def _title(question: str) -> str:
    title = " ".join(_clean(question).split())
    return title if len(title) <= MAX_TITLE else f"{title[: MAX_TITLE - 1].rstrip()}…"


class ChatState:
    """One chat that is open in the window: what the model is told, and what is saved of it."""

    def __init__(self) -> None:
        self.conversation = Conversation()
        # The last saved turn that is in the conversation. Only the history's thread uses it.
        self.last_turn: int | None = None


class Recording:
    """Saves one question and its answer.

    Everything is written by the history's own thread, in the order it was added. So saving never
    holds up an answer or a decision, and a problem with it never ends one.
    """

    def __init__(
        self, history: "ChatHistory", chat: str, question: str, state: ChatState, known: bool
    ) -> None:
        self._worker = history.worker
        self._store = history.store
        self._remembered = history.remembered
        self._chat = chat
        self._question = question
        self._state = state
        self._known = known
        self._text = ""
        self._ended = False
        self._told = False
        self._last: Future[None] | None = None
        # Used by the thread. After a problem nothing more is saved, so that what is there is
        # simply cut off, instead of missing something in the middle.
        self._turn: int | None = None
        self._problem: str | None = None

    async def start(self) -> None:
        """Save the question, and add to the conversation what is saved but not in it yet.

        That is what was said before Tuxly was started, or in another window. Raises HistoryError
        if there should be no answer: the chat was deleted, or the window shows earlier messages
        that can't be read, so that the model would answer without them.
        """

        def start() -> None:
            try:
                turn, others = self._store.start_turn(
                    self._chat,
                    _title(self._question),
                    _clean(self._question),
                    self._state.last_turn,
                    MAX_TURNS,
                    self._known,
                )
            except ChatDeletedError:
                raise
            except Exception as error:
                self._fail(error)
                if self._known and self._state.last_turn is None:
                    problem, self._problem = self._problem, None
                    raise HistoryError(f"{NOT_READ} {problem}") from error
                return
            self._turn = self._state.last_turn = turn
            # Here and not after waiting, which a stop would cut off.
            self._state.conversation.turns += filter(None, map(recall, others))

        await _finished(self._worker.submit(start))

    def add(self, message: dict[str, Any]) -> None:
        """Save something that the window was sent."""
        kind = message["type"]
        if self._ended:
            return
        if kind == "text":
            # Together, because a secret can be spread over several pieces.
            self._text += message["text"]
            return
        # The final answer has all of the last text.
        if self._text and not message.get("answer"):
            self._write({"type": "text", "text": self._text})
        self._text = ""
        self._ended = kind in ENDS
        if kind == "done":
            own_words = self._remembered(message["answer"])
            if own_words != message["answer"]:
                # Another backend may read this later, and couldn't tell them apart.
                message = {**message, "own_words": own_words}
        self._write(message)

    def close(self) -> None:
        """The answer is over, even if nobody could be told how it ended."""
        self.add({"type": "stopped"})

    async def new_problem(self) -> str | None:
        """Why the answer isn't saved, once everything so far was tried. Says it only once."""
        if self._last is not None:
            await _finished(self._last)
        if self._told:
            return None
        self._told = self._problem is not None
        return self._problem

    def _write(self, message: dict[str, Any]) -> None:
        def write() -> None:
            if self._turn is None or self._problem is not None:
                return
            try:
                self._store.add_event(self._turn, _clean_event(message))
            except Exception as error:
                self._fail(error)

        self._last = self._worker.submit(write)

    def _fail(self, error: Exception) -> None:
        if isinstance(error, HistoryError):
            self._problem = str(error)
        else:
            logger.error("Saving a chat failed", exc_info=error)
            self._problem = UNEXPECTED


class ChatHistory:
    def __init__(self, remembered: Callable[[str], str]) -> None:
        self.store = ChatStore()
        self.remembered = remembered
        # One thread, so that everything happens in order. It finishes its work before Tuxly ends.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chat-history")
        self.worker.submit(self._clean_up)

    def _clean_up(self) -> None:
        try:
            problem = self.store.clean_up()
        except HistoryError as error:
            problem = str(error)
        if problem:
            logger.warning("%s", problem)

    async def run(self, function: Callable[..., Result], *args: Any) -> Result:
        return await _finished(self.worker.submit(function, *args))

    async def load(self, chat: str) -> SavedChat | None:
        saved = await self.run(self.store.load_chat, chat)
        return saved and replace(saved, turns=[_readable(turn) for turn in saved.turns])

    def record(self, chat: str, question: str, state: ChatState, known: bool) -> Recording:
        """`known`: the window shows the chat as a saved one."""
        return Recording(self, chat, question, state, known)


NOT_SAVED = "What it returned was not saved. Check again if it matters."
NOT_KNOWN = "It is not known whether it was made."
DECISIONS = {
    "approved": NOT_KNOWN,
    "denied": "The person said no. Nothing was changed.",
    "expired": "The person didn't answer in time. Nothing was changed.",
    "stopped": "Stopped before the person decided. Nothing was changed.",
}
RESULTS = {"done": "Approved and made.", "failed": "Approved, but it failed.", "unknown": NOT_KNOWN}
# The same for a request that changes nothing, such as reading the health of a disk.
READING = {
    NOT_KNOWN: "It is not known whether it was read.",
    **{text: text.replace("changed", "read") for text in DECISIONS.values() if text != NOT_KNOWN},
    RESULTS["done"]: "Approved and read.",
}


def _readable(turn: SavedTurn) -> SavedTurn:
    return replace(turn, events=readable(turn.events))


def recall(saved: SavedTurn) -> Turn | None:
    """What the model is told about a turn of a reopened chat.

    It has less than during the chat, because the results of the tools are not saved. None if it
    ended before it was saved which model it is for: then it may have been meant to stay offline.
    """
    saved = _readable(saved)
    if {event["type"] for event in saved.events} <= {"error", "stopped"}:
        return None
    turn = Turn(saved.question)
    ended = any(event["type"] in ENDS for event in saved.events)
    of_type: dict[str, dict[str, dict[str, Any]]] = {"approval_end": {}, "approval_result": {}}
    for event in saved.events:
        if event["type"] in of_type:
            of_type[event["type"]][event["id"]] = event
    for event in saved.events:
        match event:
            case {"type": "model"}:
                turn.used = event["model"]
            case {"type": "tool_end", "makes_changes": False}:
                failed = " It didn't work." if event["is_error"] else ""
                text = f"{event['label']}.{failed} {NOT_SAVED}"
                turn.record(event["name"], {}, ToolResult(text, event["is_error"]))
            case {"type": "approval"}:
                end = of_type["approval_end"].get(event["id"])
                result = of_type["approval_result"].get(event["id"])
                # If the end of the answer was saved, a decision before it was too.
                text = (
                    DECISIONS[end["outcome"] if end else "stopped"] if end or ended else NOT_KNOWN
                )
                kind = event["kind"]
                if kind == "plan":
                    if end and end["outcome"] == "approved":
                        text = _plan_text(event, saved.events, ended)
                    asked = {"goal": event["goal"]}
                else:
                    if result:
                        text = RESULTS[result["outcome"]]
                    if event.get("only_reads"):
                        text, kind = READING.get(text, text), "reading"
                    if result:
                        text = f"{text} {result['text']}".rstrip()
                    asked = {"command": event["command"]}
                turn.record(f"asked about a {kind}", asked, ToolResult(text))
            case {"type": "done"}:
                turn.answer = event.get("own_words", event["answer"])
    return turn


def _plan_text(plan: dict[str, Any], events: list[dict[str, Any]], ended: bool) -> str:
    progress = {
        event["number"]: event
        for event in events
        if event["type"] == "plan_step" and event["id"] == plan["id"]
    }
    lines = ["Approved. How far it got:"]
    for number, step in enumerate(plan["steps"], start=1):
        unseen = "not started" if ended else "not known"
        last = progress.get(number, {"status": unseen, "message": "", "undo": ""})
        # Without an end, nobody knows how far it got.
        status = "not known" if last["status"] == "running" else last["status"]
        facts = " ".join(filter(None, (f"{status}.", last["message"], last["undo"])))
        lines.append(f"{number}. {step['action']}: {facts}")
    return "\n".join(lines)
