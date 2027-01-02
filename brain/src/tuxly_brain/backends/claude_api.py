"""Online backend that uses the Claude API with the user's own key."""

import asyncio
import os
import re
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

import anthropic

from ..tools import TOOLS
from ..tools.redact import HIDDEN, redact
from .base import (
    OFFLINE_HINT,
    Backend,
    BackendError,
    Done,
    Event,
    Fact,
    Notice,
    Request,
    TextChunk,
    ToolEnded,
    ToolStarted,
    Usage,
    tool_label,
)

MODEL_VARIABLE = "TUXLY_API_MODEL"
DEFAULT_MODEL = "claude-opus-5-6"
# Always given to the client. Otherwise ANTHROPIC_BASE_URL could send the key somewhere else.
ADDRESS = "https://api.anthropic.com"

MAX_STEPS = 30
# For one reply, with the model's thinking. It is a limit, not what an answer normally costs.
MAX_TOKENS = 32_000
# While the model thinks, the API keeps sending signs of life. So silence means a lost connection.
# It takes much less to find out that there is none at all.
TIMEOUT = anthropic.Timeout(120, connect=3)
# In seconds, before trying again when the API can't be reached or has a problem.
RETRY_WAITS = (0.5, 2.0)
# The API says how long to wait after too many requests. If that is longer, the user is told.
MAX_WAIT = 20
MAX_DETAILS = 500

# What a key can look like in a header. The error for anything else would repeat it.
SENDABLE = re.compile(r"[!-~]+")
SPENDING_LIMITS = (
    "enforced_spend_limit_reached",
    "contract_spend_limit_reached",
    "linked_organization_spend_limit_reached",
)

UNUSABLE = (
    "Your Claude API key has spaces or other characters that no key has. Copy it again from "
    "https://platform.claude.com, and set it as ANTHROPIC_API_KEY."
)
NOT_ACCEPTED = (
    "The Claude API didn't accept your key. It may be mistyped, expired or deleted. Check it at "
    "https://platform.claude.com, and set it again as ANTHROPIC_API_KEY."
)
NO_CREDIT = (
    "Your Claude API account can't pay for this request. Check your credit and payment details at "
    "https://platform.claude.com."
)
SPENDING_LIMIT = (
    "Your Claude API account has reached its spending limit, so it gives no more answers for now. "
    "You can see and change the limit at https://platform.claude.com."
)
NOT_ALLOWED = "Your Claude API key isn't allowed to do this. Check its settings at https://platform.claude.com."
NO_MODEL = (
    "Your Claude API account can't use the model {model}. Set "
    f"{MODEL_VARIABLE} to another one, or unset it to use {DEFAULT_MODEL}."
)
TOO_MANY_REQUESTS = "Your Claude API account sent too much in a short time. {wait}, then ask again."
TROUBLE = "The Claude API has a problem or is overloaded. Try again in a few minutes."
TOO_LARGE = (
    "This is too long for the online model. Ask about one thing at a time, or start a new chat."
)
REFUSED = "The Claude API didn't accept the request."
LOST = (
    "The connection to Claude was lost before the answer was finished. Check your internet "
    "connection and ask again. What Tuxly had already done stays done."
)
DECLINED = (
    "Claude's safety check stopped this answer, so what you see of it isn't complete. It can also "
    "stop harmless questions, for example about security. Try to ask it in another way."
)
CUT_OFF = (
    "The answer got too long and was cut off, so it isn't complete. Ask a more specific question."
)
UNREADABLE = "Claude's answer could not be read. Try asking again."
NO_ANSWER = "Claude gave no answer. Try asking again."
TOO_MANY_STEPS = (
    "The online model kept checking without reaching an answer. Try a more specific question."
)


def _notice(model: str) -> Notice:
    return Notice(
        "Every answer is charged to your Claude API account",
        (
            Fact(
                "Which model answers",
                f"{model}, an online model from Anthropic. Tuxly uses it because it found your "
                "API key.",
            ),
            Fact(
                "What is sent to Anthropic",
                "Your questions, the earlier messages of the chat, and what the checks find, "
                "which can include log lines, IP addresses and file names. This can also be "
                "Tuxly's notes about earlier problems, and parts of the files of a project that "
                "you name.",
            ),
            Fact(
                "What it costs",
                "Anthropic charges your API account for each request, and one question can take "
                "several. Tuxly has no spending limit, but you can set one at "
                "platform.claude.com.",
            ),
            Fact(
                "If you don't want that",
                "To use your Claude login instead, remove the key from ANTHROPIC_API_KEY and from "
                "Tuxly's .env file. To send nothing, set TUXLY_OFFLINE=1, which uses the offline "
                "model. Then start Tuxly again.",
            ),
        ),
    )


def _tools() -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
        for tool in TOOLS.values()
    ]


def _waiting_time(error: anthropic.APIStatusError) -> float | None:
    """How many seconds the API wants us to wait, if it says so."""
    try:
        seconds = float(error.response.headers.get("retry-after", ""))
    except ValueError:
        return None
    return seconds if 0 <= seconds < float("inf") else None


def _wait_text(seconds: float | None) -> str:
    if seconds is None:
        return "Wait a minute"
    if seconds <= 90:
        return f"Wait {max(1, round(seconds))} seconds"
    if seconds <= 90 * 60:
        return f"Wait {round(seconds / 60)} minutes"
    return f"Wait {round(seconds / 3600)} hours"


def _pause(error: anthropic.APIError, attempt: int) -> float | None:
    """How long to wait before the same request can be sent again, or None if it shouldn't be.

    The SDK would do this too, but it waits as long as the API says, which can be many minutes
    without a word to the user.
    """
    if attempt >= len(RETRY_WAITS) or isinstance(error, anthropic.APITimeoutError):
        return None
    if isinstance(error, anthropic.APIConnectionError):
        return RETRY_WAITS[attempt]
    if not isinstance(error, anthropic.APIStatusError):
        return None
    if error.response.headers.get("x-should-retry") == "false":
        return None
    wait = _waiting_time(error)
    if error.status_code == 429:
        # Without a waiting time, it is a spending limit.
        return wait if wait is not None and wait <= MAX_WAIT else None
    if error.status_code >= 500 or error.type in ("overloaded_error", "api_error"):
        wait = RETRY_WAITS[attempt] if wait is None else wait
        return wait if wait <= MAX_WAIT else None
    return None


class ClaudeApiBackend(Backend):
    """`key` is only ever sent to the API. It is in no event, error or saved text."""

    def __init__(self, key: str) -> None:
        self._key = key
        self.address = ADDRESS
        self.model = os.environ.get(MODEL_VARIABLE, "").strip() or DEFAULT_MODEL
        # In case the key was put into the wrong variable.
        self.notice = _notice(redact(self.model.replace(key, HIDDEN)))

    async def _events(self, request: Request) -> AsyncGenerator[Event, None]:
        if not SENDABLE.fullmatch(self._key):
            raise BackendError(UNUSABLE, "key")
        # The API checks that nothing before a reply was changed, so this list only ever grows.
        messages: list[dict[str, Any]] = [{"role": "user", "content": request.prompt}]
        async with anthropic.AsyncAnthropic(
            api_key=self._key,
            base_url=ADDRESS,
            timeout=TIMEOUT,
            max_retries=0,
            open_telemetry=False,
        ) as client:
            for _ in range(MAX_STEPS):
                replies: list[anthropic.types.Message] = []
                async with aclosing(self._reply(client, request, messages, replies)) as chunks:
                    async for text in chunks:
                        yield TextChunk(text)
                reply = replies[0]
                calls = [block for block in reply.content if block.type == "tool_use"]
                # After any other reason, a tool call can be cut off in the middle.
                if reply.stop_reason != "tool_use" or not calls:
                    yield Done(self._answer(reply))
                    return
                messages.append({"role": "assistant", "content": reply.content})
                results = []
                for call in calls:
                    label = tool_label(call.name, call.input)
                    yield ToolStarted(call.id, call.name, label.running)
                    started = time.monotonic()
                    result = await request.run_tool(call.name, call.input)
                    yield ToolEnded(
                        call.id,
                        call.name,
                        label.running if result.is_error else label.finished,
                        duration_ms=round((time.monotonic() - started) * 1000),
                        is_error=result.is_error,
                    )
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "content": result.text,
                            "is_error": result.is_error,
                        }
                    )
                messages.append({"role": "user", "content": results})
        raise BackendError(TOO_MANY_STEPS)

    async def _reply(
        self,
        client: anthropic.AsyncAnthropic,
        request: Request,
        messages: list[dict[str, Any]],
        replies: list[anthropic.types.Message],
    ) -> AsyncGenerator[str, None]:
        """Yield the text of one reply, and then add all of it to `replies`."""
        attempt = 0
        while True:
            arrived = False
            try:
                async with client.messages.stream(
                    model=self.model,
                    max_tokens=MAX_TOKENS,
                    # Reading the same text again costs a fraction. The first mark is for the
                    # tools and instructions, which every question shares, and the second is for
                    # everything so far, which the next step sends again.
                    system=[
                        {
                            "type": "text",
                            "text": request.system_prompt,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                    cache_control={"type": "ephemeral"},
                    tools=_tools(),
                    messages=messages,
                ) as stream:
                    try:
                        async for event in stream:
                            arrived = True
                            if event.type == "text":
                                yield event.text
                        replies.append(await stream.get_final_message())
                    finally:
                        # Also after a stop or a lost connection, because that is charged too.
                        if arrived:
                            request.record_usage(_usage(stream.current_message_snapshot))
                return
            except anthropic.APIError as error:
                # Once a part has arrived, trying again would show it twice.
                pause = None if arrived else _pause(error, attempt)
                if pause is None:
                    raise self._failure(error, arrived) from error
            except ValueError as error:
                # The SDK's error for a tool call that isn't JSON.
                raise BackendError(UNREADABLE) from error
            attempt += 1
            await asyncio.sleep(pause)

    def _answer(self, reply: anthropic.types.Message) -> str:
        match reply.stop_reason:
            case "end_turn" | "stop_sequence":
                text = "".join(block.text for block in reply.content if block.type == "text")
                if not text.strip():
                    raise BackendError(NO_ANSWER)
                return text
            case "refusal":
                details = reply.stop_details.explanation if reply.stop_details else None
                raise BackendError(self._with_details(DECLINED, details))
            case "max_tokens":
                raise BackendError(CUT_OFF)
            case "model_context_window_exceeded":
                raise BackendError(TOO_LARGE)
            case None:
                raise BackendError(LOST, "offline")
            case reason:
                raise BackendError(self._with_details(UNREADABLE, f"stopped with {reason}"))

    def _failure(self, error: anthropic.APIError, arrived: bool) -> BackendError:
        if isinstance(error, anthropic.APIConnectionError):
            details = str(error.__cause__ or error)
            return BackendError(
                self._with_details(LOST if arrived else OFFLINE_HINT, details), "offline"
            )
        if not isinstance(error, anthropic.APIStatusError):
            return BackendError(self._with_details(UNREADABLE, error.message))
        # An error in the middle of an answer has the status 200, and only its type says more.
        status, kind = error.status_code, error.type
        if status == 401 or kind == "authentication_error":
            return BackendError(self._with_details(NOT_ACCEPTED, error.api_message), "key")
        if status == 402 or kind == "billing_error":
            text = NO_CREDIT
        elif error.error_code in SPENDING_LIMITS:
            text = SPENDING_LIMIT
        elif status == 429 or kind == "rate_limit_error":
            text = TOO_MANY_REQUESTS.format(wait=_wait_text(_waiting_time(error)))
        elif status == 403 or kind == "permission_error":
            text = NOT_ALLOWED
        elif status == 404 or kind == "not_found_error":
            text = NO_MODEL.format(model=self.model)
        elif status == 413 or kind == "request_too_large":
            text = TOO_LARGE
        elif status >= 500 or kind in ("overloaded_error", "api_error", "timeout_error"):
            text = TROUBLE
        else:
            text = REFUSED
        return BackendError(self._with_details(text, error.api_message))

    def _with_details(self, text: str, details: str | None) -> str:
        if not details:
            return text
        details = redact(details.replace(self._key, HIDDEN))
        return f"{text}\nDetails: {details[:MAX_DETAILS]}"


def _usage(message: anthropic.types.Message) -> Usage:
    used = message.usage
    return Usage(
        model=message.model,
        input_tokens=used.input_tokens,
        output_tokens=used.output_tokens,
        cache_write_tokens=used.cache_creation_input_tokens or 0,
        cache_read_tokens=used.cache_read_input_tokens or 0,
        complete=message.stop_reason is not None,
    )
