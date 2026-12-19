import asyncio

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    CLINotFoundError,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    query,
)

from tuxly_brain.backends import Answer, BackendError, ToolStarted, agent_sdk
from tuxly_brain.backends.agent_sdk import AgentSdkBackend, build_options
from tuxly_brain.tools import TOOLS

EXPECTED_TOOLS = {
    "mcp__tuxly__cleanup_candidates",
    "mcp__tuxly__disk_usage",
    "mcp__tuxly__disks_and_partitions",
    "mcp__tuxly__largest_files",
    "mcp__tuxly__largest_folders",
    "mcp__tuxly__network_status",
    "mcp__tuxly__recent_logs",
    "mcp__tuxly__services",
    "mcp__tuxly__system_overview",
}


def test_options_turn_off_everything_but_our_tools(tmp_path):
    options = build_options(str(tmp_path))
    assert options.tools == []
    assert set(options.allowed_tools) == EXPECTED_TOOLS
    assert list(options.mcp_servers) == ["tuxly"]
    assert options.strict_mcp_config is True
    assert options.permission_mode == "dontAsk"
    assert options.setting_sources == []
    assert options.skills == []
    assert options.verbatim_prompts is True


def test_sdk_really_exposes_only_our_tools(tmp_path, monkeypatch):
    """Start the real SDK and read the tool list it announces before contacting a model.

    An empty config folder means there is no login, so it stops there and calls no model.
    """
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")

    async def announced_tools():
        messages = query(prompt="hi", options=build_options(str(tmp_path)))
        try:
            async for message in messages:
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    return message.data["tools"]
        finally:
            await messages.aclose()

    assert set(asyncio.run(asyncio.wait_for(announced_tools(), 60))) == EXPECTED_TOOLS


def test_handler_passes_results_and_errors_through(commands):
    commands.reply("systemctl", stdout="")
    good = asyncio.run(agent_sdk._sdk_tool(TOOLS["services"]).handler({}))
    assert good["is_error"] is False
    assert "No failed services." in good["content"][0]["text"]

    bad = asyncio.run(agent_sdk._sdk_tool(TOOLS["recent_logs"]).handler({"lines": 0}))
    assert bad["is_error"] is True


def init(tools):
    return SystemMessage(subtype="init", data={"tools": tools})


def result(**kwargs):
    fields = {
        "subtype": "success",
        "duration_ms": 1,
        "duration_api_ms": 1,
        "is_error": False,
        "num_turns": 1,
        "session_id": "s",
    }
    return ResultMessage(**{**fields, **kwargs})


def ask(monkeypatch, *messages):
    async def fake_query(**_):
        for message in messages:
            if isinstance(message, Exception):
                raise message
            yield message

    async def collect():
        return [event async for event in AgentSdkBackend().ask("question")]

    monkeypatch.setattr(agent_sdk, "query", fake_query)
    return asyncio.run(collect())


def test_ask_yields_progress_then_the_answer(monkeypatch):
    use = ToolUseBlock(id="1", name="mcp__tuxly__services", input={})
    events = ask(
        monkeypatch,
        init(sorted(EXPECTED_TOOLS)),
        AssistantMessage(content=[TextBlock(text="Let me look."), use], model="m"),
        result(result="All fine."),
    )
    assert events == [ToolStarted("services"), Answer("All fine.")]


def test_ask_stops_if_an_unexpected_tool_appears(monkeypatch):
    with pytest.raises(BackendError, match="Bash"):
        ask(monkeypatch, init([*EXPECTED_TOOLS, "Bash"]), result(result="never shown"))


def test_not_logged_in_explains_what_to_do(monkeypatch):
    failed = AssistantMessage(content=[], model="m", error="authentication_failed")
    with pytest.raises(BackendError, match="Not logged in(.|\n)*/login"):
        ask(monkeypatch, failed, result(is_error=True, result="Not logged in"))


def test_offline_is_explained(monkeypatch):
    failure = {"is_error": True, "result": "API Error", "terminal_reason": "api_error"}
    with pytest.raises(BackendError, match="needs an internet connection"):
        ask(monkeypatch, result(**failure))
    with pytest.raises(BackendError) as error:
        ask(monkeypatch, result(**failure, api_error_status=529))
    assert "internet" not in str(error.value)


def test_sdk_errors_become_backend_errors(monkeypatch):
    with pytest.raises(BackendError, match="Too many turns"):
        ask(
            monkeypatch,
            result(is_error=True, subtype="error_max_turns", errors=["Too many turns"]),
        )
    with pytest.raises(BackendError, match="not found"):
        ask(monkeypatch, CLINotFoundError("Claude Code not found"))
