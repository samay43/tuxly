"""Online backend that uses the Claude Agent SDK and the login already on this machine."""

import asyncio
import tempfile
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    ResultMessage,
    SdkMcpTool,
    SystemMessage,
    ToolUseBlock,
    create_sdk_mcp_server,
    query,
)

from ..prompts import load_system_prompt
from ..tools import TOOLS, Tool, run_tool
from .base import Answer, Backend, BackendError, Event, ToolStarted

SERVER_NAME = "tuxly"
TOOL_PREFIX = f"mcp__{SERVER_NAME}__"
MAX_TURNS = 15
LOGIN_HINT = "Log in by running `claude` in a terminal and typing /login, then try again."
OFFLINE_HINT = (
    "Could not reach the model. Tuxly needs an internet connection for now; "
    "a model that works offline is planned."
)
# The default keeps retrying for about three minutes, which looks like a hang when offline.
MAX_RETRIES = "3"


def _sdk_tool(tool: Tool) -> SdkMcpTool[Any]:
    async def handler(arguments: dict[str, Any]) -> dict[str, Any]:
        # Tools wait on commands, so a thread keeps the event loop free.
        result = await asyncio.to_thread(run_tool, tool.name, arguments)
        return {"content": [{"type": "text", "text": result.text}], "is_error": result.is_error}

    return SdkMcpTool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        handler=handler,
    )


def build_options(cwd: str) -> ClaudeAgentOptions:
    """SDK options that leave the model with Tuxly's tools and nothing else."""
    return ClaudeAgentOptions(
        system_prompt=load_system_prompt(),
        # The lockdown: no built-in tools, only our server, and refuse anything not listed.
        tools=[],
        mcp_servers={
            SERVER_NAME: create_sdk_mcp_server(
                SERVER_NAME, tools=[_sdk_tool(tool) for tool in TOOLS.values()]
            )
        },
        strict_mcp_config=True,
        allowed_tools=[TOOL_PREFIX + name for name in TOOLS],
        permission_mode="dontAsk",
        # Ignore the user's own settings, hooks and skills.
        setting_sources=[],
        skills=[],
        # Otherwise "@/some/file" in a question would read that file without using a tool.
        verbatim_prompts=True,
        # Tool results can hold private log lines, so don't save the conversation.
        extra_args={"no-session-persistence": None},
        env={"CLAUDE_CODE_MAX_RETRIES": MAX_RETRIES},
        max_turns=MAX_TURNS,
        cwd=cwd,
    )


def _check_tools(available: list[str]) -> None:
    """Stop if the SDK offers the model anything beyond our registry."""
    unexpected = set(available) - {TOOL_PREFIX + name for name in TOOLS}
    if unexpected:
        raise BackendError(f"Stopped: unexpected tools were enabled: {sorted(unexpected)}")


def _failure_text(message: ResultMessage, login_failed: bool) -> str:
    text = message.result or "; ".join(message.errors or []) or message.subtype
    if login_failed:
        return f"{text}\n{LOGIN_HINT}"
    # A failed request with no HTTP status never reached the server.
    if message.terminal_reason == "api_error" and message.api_error_status is None:
        return f"{OFFLINE_HINT}\nDetails: {text}"
    return text


class AgentSdkBackend(Backend):
    async def ask(self, question: str) -> AsyncGenerator[Event, None]:
        login_failed = False
        # An empty working folder means no project files can leak into the conversation.
        with tempfile.TemporaryDirectory(prefix="tuxly-") as cwd:
            try:
                async with aclosing(query(prompt=question, options=build_options(cwd))) as messages:
                    async for message in messages:
                        if isinstance(message, SystemMessage) and message.subtype == "init":
                            _check_tools(message.data["tools"])
                        elif isinstance(message, AssistantMessage):
                            login_failed = message.error == "authentication_failed"
                            for block in message.content:
                                if isinstance(block, ToolUseBlock):
                                    yield ToolStarted(block.name.removeprefix(TOOL_PREFIX))
                        elif isinstance(message, ResultMessage):
                            if message.is_error:
                                raise BackendError(_failure_text(message, login_failed))
                            yield Answer(message.result or "")
            except ClaudeSDKError as error:
                raise BackendError(str(error)) from error
