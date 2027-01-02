"""Chooses between the online and the offline model, for each question when it comes."""

import time
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import replace
from functools import cached_property

from ..prompts import DEFAULT_MODE, Mode
from ..settings import load_settings
from ..tools import Approve, Change, Plan, Report
from .base import (
    NOTICE_OPEN,
    Backend,
    Event,
    Failed,
    ModelChosen,
    Notice,
    Request,
)
from .connection import why_unreachable
from .conversation import Conversation, ModelUsed

# In seconds.
STILL_CONNECTED = 60

OFFLINE_ANSWERS = "The offline model on this computer answers, which can take a few minutes."
OFFLINE_ANSWERS_AGAIN = (
    "So the offline model on this computer answers from the start, which can take a few minutes."
)
ONLY_OFFLINE = "Tuxly stays offline from here on."
UNKNOWN_CHOICE = (
    "Tuxly can't read whether it may go online, so it stays offline. `tuxly memory show` says why."
)
ONLINE_AGAIN = "The online model answers again."
LEFT_OUT = (
    "What was said in this chat while Tuxly had to stay offline is left out from here on, so that "
    "it never gets to the online model."
)
OFFLINE_CHOICE = "To use the offline model instead, start Tuxly with --offline."
NOT_REPEATED = (
    "The connection to the online model was lost. Tuxly had already asked you about a change, so "
    "it doesn't start again by itself: the change could be made twice. Look above for what was "
    "done. If you ask again without a connection, the offline model answers."
)


class SwitchingBackend(Backend):
    """Uses the online model if the user allows it and it can be reached, otherwise the offline one.

    `make_online` is only called for a question that may go online. Without it, none may.
    """

    def __init__(self, offline: Backend, make_online: Callable[[], Backend] | None = None) -> None:
        self._offline = offline
        self._make_online = make_online
        self._online_answers = 0
        # While an answer just worked, the connection isn't checked before the next question.
        self._check_after = 0.0

    @cached_property
    def online(self) -> Backend:
        assert self._make_online is not None
        return self._make_online()

    def _stays_offline(self) -> bool:
        return self._make_online is None or load_settings().connection == "offline_only"

    @property
    def notice(self) -> Notice | None:
        return None if self._stays_offline() else self.online.notice

    def confirm(self, notice_id: str) -> None:
        if not self._stays_offline():
            self.online.confirm(notice_id)

    @property
    def answering_online(self) -> bool:
        return self._online_answers > 0

    def remembered(self, answer: str) -> str:
        # Only the offline backend adds something, and nobody else would write exactly that.
        return self._offline.remembered(answer)

    def _events(self, request: Request) -> AsyncGenerator[Event, None]:
        raise NotImplementedError("It has no model of its own, and passes each question on.")

    async def ask(
        self,
        question: str,
        approve: Approve | None = None,
        conversation: Conversation | None = None,
        report: Report | None = None,
        mode: Mode = DEFAULT_MODE,
    ) -> AsyncGenerator[Event, None]:
        before = conversation.turns[-1].used if conversation and conversation.turns else None
        asked_about_change = False

        async def watched(change: Change | Plan) -> bool:
            nonlocal asked_about_change
            asked_about_change = True
            return await approve(change)

        left_out = [LEFT_OUT] if before == "offline_only" else []
        problem = lost = None
        # Nothing waits between this and counting the answer. So a choice to stay offline is seen
        # here, or the server sees `answering_online` and refuses it.
        stays_offline = self._stays_offline()
        if not stays_offline:
            if self.online.notice is not None:
                yield Failed(NOTICE_OPEN)
                return
            self._online_answers += 1
            try:
                if time.monotonic() >= self._check_after:
                    problem = await self._why_unreachable()
                    # Another window or a terminal can have changed it during the check.
                    stays_offline = self._stays_offline()
                if problem is None and not stays_offline:
                    back = [ONLINE_AGAIN] if before in ("offline", "offline_only") else []
                    yield ModelChosen("online", " ".join(back + left_out))
                    failed = None
                    answer = self.online.ask(
                        question, approve and watched, conversation, report, mode, "online"
                    )
                    async with aclosing(answer) as events:
                        async for event in events:
                            if isinstance(event, Failed):
                                failed = event
                                break
                            yield event
                    if failed is None:
                        self._check_after = time.monotonic() + STILL_CONNECTED
                        return
                    self._check_after = 0.0
                    if failed.kind == "offline" and asked_about_change:
                        yield Failed(NOT_REPEATED, "offline")
                        return
                    if failed.kind == "offline" and not self._stays_offline():
                        lost = await self._why_unreachable()
                        stays_offline = self._stays_offline()
                    if lost is None:
                        yield _with_choice(failed)
                        return
            finally:
                self._online_answers -= 1

        used: ModelUsed = "offline_only" if stays_offline else "offline"
        if lost:
            lines = [lost, OFFLINE_ANSWERS_AGAIN]
        elif used == "offline":
            lines = [problem, OFFLINE_ANSWERS, *left_out] if before != "offline" else []
        elif self._make_online is not None and load_settings().problem:
            lines = [UNKNOWN_CHOICE, OFFLINE_ANSWERS]
        else:
            lines = [ONLY_OFFLINE, OFFLINE_ANSWERS] if before == "online" else []
        yield ModelChosen(used, " ".join(lines))
        answer = self._offline.ask(question, approve, conversation, report, mode, used)
        async with aclosing(answer) as events:
            async for event in events:
                yield event

    async def model_in_use(self) -> ModelUsed:
        if self._stays_offline():
            return "offline_only"
        return "offline" if await self._why_unreachable() else "online"

    async def _why_unreachable(self) -> str | None:
        address = self.online.address
        problem = None if address is None else await why_unreachable(address)
        if problem:
            self._check_after = 0.0
        return problem


def _with_choice(failed: Failed) -> Failed:
    """Problems with the login, a limit or the model stay visible, with the other way to go on."""
    if failed.kind in ("offline", "internal"):
        # The first already says it.
        return failed
    return replace(failed, message=f"{failed.message}\n{OFFLINE_CHOICE}")
