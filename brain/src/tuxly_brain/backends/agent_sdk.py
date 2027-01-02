"""Online backend that uses the Claude Agent SDK and the login already on this machine."""

import tempfile
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    CLINotFoundError,
    ResultMessage,
    SdkMcpTool,
    StreamEvent,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    query,
)

from ..tools import TOOLS, ChangeTool, Label, Tool
from .base import (
    OFFLINE_HINT,
    Backend,
    BackendError,
    Done,
    Event,
    Request,
    RunTool,
    TextChunk,
    ToolEnded,
    ToolStarted,
    tool_label,
)

SERVER_NAME = "tuxly"
TOOL_PREFIX = f"mcp__{SERVER_NAME}__"
MAX_TURNS = 30
LOGIN_HINT = (
    "Log in by running `claude` in a terminal and typing /login, then try again. "
    "Or use your own Claude API key by setting ANTHROPIC_API_KEY."
)
# The packaged app doesn't bring Anthropic's program along.
CLAUDE_MISSING = (
    "Using Claude with your login needs Claude Code, which isn't installed on this computer. Get "
    "it from https://code.claude.com/docs/en/setup and log in with it, then try again. Tuxly also "
    "works without it: with your own Claude API key in ANTHROPIC_API_KEY, or offline with "
    "`tuxly ask --offline`."
)
# The default keeps retrying for about three minutes, which looks like a hang when offline.
MAX_RETRIES = "3"
# A tool call can wait for the user's approval and then for a long installation. These are close to
# the defaults, but set here so that the user's own environment can't cut a change off halfway.
TOOL_LIMITS = {
    # A day, in milliseconds.
    "MCP_TOOL_TIMEOUT": str(24 * 60 * 60 * 1000),
    # Don't answer the model before the tool has finished.
    "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS": "0",
}


def _sdk_tool(tool: Tool | ChangeTool, run_tool: RunTool) -> SdkMcpTool[Any]:
    async def handler(arguments: dict[str, Any]) -> dict[str, Any]:
        result = await run_tool(tool.name, arguments)
        return {"content": [{"type": "text", "text": result.text}], "is_error": result.is_error}

    return SdkMcpTool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        handler=handler,
    )


def build_options(cwd: str, request: Request) -> ClaudeAgentOptions:
    """SDK options that leave the model with Tuxly's tools and nothing else."""
    return ClaudeAgentOptions(
        # A plain string replaces the SDK's own system prompt. The SDK still adds a note with the
        # kernel and working folder to the conversation. Only its simple mode leaves that out,
        # and simple mode needs an API key, so system.md tells the model not to rely on it.
        system_prompt=request.system_prompt,
        # The lockdown: no built-in tools, only our server, and refuse anything not listed.
        tools=[],
        mcp_servers={
            SERVER_NAME: create_sdk_mcp_server(
                SERVER_NAME, tools=[_sdk_tool(tool, request.run_tool) for tool in TOOLS.values()]
            )
        },
        strict_mcp_config=True,
        allowed_tools=[TOOL_PREFIX + name for name in TOOLS],
        permission_mode="dontAsk",
        # Ignore the user's and the project's settings, CLAUDE.md files, hooks and skills.
        setting_sources=[],
        skills=[],
        # Otherwise "@/some/file" in a question would read that file without using a tool.
        verbatim_prompts=True,
        # Tool results can hold private log lines, so don't save the conversation.
        extra_args={"no-session-persistence": None},
        env={"CLAUDE_CODE_MAX_RETRIES": MAX_RETRIES, **TOOL_LIMITS},
        max_turns=MAX_TURNS,
        include_partial_messages=True,
        cwd=cwd,
    )


def _check_tools(available: list[str]) -> None:
    """Stop if the SDK offers the model anything beyond our registry."""
    unexpected = set(available) - {TOOL_PREFIX + name for name in TOOLS}
    if unexpected:
        raise BackendError(
            f"Stopped: unexpected tools were enabled: {sorted(unexpected)}", "internal"
        )


def _failure(message: ResultMessage, login_failed: bool) -> BackendError:
    text = message.result or "; ".join(message.errors or []) or message.subtype
    if login_failed:
        return BackendError(f"{text}\n{LOGIN_HINT}", "login")
    # A failed request with no HTTP status never reached the server.
    if message.terminal_reason == "api_error" and message.api_error_status is None:
        return BackendError(f"{OFFLINE_HINT}\nDetails: {text}", "offline")
    return BackendError(text)


def _text_delta(message: StreamEvent) -> str:
    event = message.event
    if event.get("type") == "content_block_delta" and event["delta"].get("type") == "text_delta":
        return event["delta"]["text"]
    return ""


class AgentSdkBackend(Backend):
    async def _events(self, request: Request) -> AsyncGenerator[Event, None]:
        login_failed = False
        running: dict[str, tuple[str, Label, float]] = {}
        # An empty working folder means no project files can leak into the conversation.
        with tempfile.TemporaryDirectory(prefix="tuxly-") as cwd:
            try:
                async with aclosing(
                    query(prompt=request.prompt, options=build_options(cwd, request))
                ) as messages:
                    async for message in messages:
                        if isinstance(message, SystemMessage) and message.subtype == "init":
                            _check_tools(message.data["tools"])
                        elif isinstance(message, StreamEvent):
                            if text := _text_delta(message):
                                yield TextChunk(text)
                        elif isinstance(message, AssistantMessage):
                            login_failed = message.error == "authentication_failed"
                            for block in message.content:
                                if isinstance(block, ToolUseBlock):
                                    name = block.name.removeprefix(TOOL_PREFIX)
                                    label = tool_label(name, block.input)
                                    running[block.id] = (name, label, time.monotonic())
                                    yield ToolStarted(block.id, name, label.running)
                        elif isinstance(message, UserMessage):
                            for block in message.content:
                                if isinstance(block, ToolResultBlock):
                                    name, label, started = running.pop(block.tool_use_id)
                                    yield ToolEnded(
                                        block.tool_use_id,
                                        name,
                                        label.running if block.is_error else label.finished,
                                        duration_ms=round((time.monotonic() - started) * 1000),
                                        is_error=bool(block.is_error),
                                    )
                        elif isinstance(message, ResultMessage):
                            if message.is_error:
                                raise _failure(message, login_failed)
                            yield Done(message.result or "")
            except CLINotFoundError as error:
                raise BackendError(CLAUDE_MISSING, "login") from error
            except ClaudeSDKError as error:
                raise BackendError(str(error)) from error
