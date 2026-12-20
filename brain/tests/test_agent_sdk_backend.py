import asyncio
from types import SimpleNamespace

from claude_agent_sdk import (
    AssistantMessage,
    CLINotFoundError,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)

from tuxly_brain.backends import Done, Failed, TextChunk, ToolEnded, ToolStarted, agent_sdk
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


def stream(text):
    delta = {"type": "text_delta", "text": text}
    event = {"type": "content_block_delta", "index": 0, "delta": delta}
    return StreamEvent(uuid="u", session_id="s", event=event)


def failure_message(monkeypatch, *messages):
    [event] = ask(monkeypatch, *messages)
    assert isinstance(event, Failed)
    return event.message


def test_ask_streams_text_and_tools_then_the_answer(monkeypatch):
    use = ToolUseBlock(id="1", name="mcp__tuxly__services", input={})
    clock = iter([10.0, 10.25])
    monkeypatch.setattr(agent_sdk, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    events = ask(
        monkeypatch,
        init(sorted(EXPECTED_TOOLS)),
        StreamEvent(uuid="u", session_id="s", event={"type": "message_start"}),
        stream("Let me "),
        stream("look."),
        AssistantMessage(content=[TextBlock(text="Let me look."), use], model="m"),
        UserMessage(content=[ToolResultBlock(tool_use_id="1", content="ok")]),
        stream("All fine."),
        AssistantMessage(content=[TextBlock(text="All fine.")], model="m"),
        result(result="All fine."),
    )
    label = TOOLS["services"].progress
    assert events == [
        TextChunk("Let me "),
        TextChunk("look."),
        ToolStarted("1", "services", label),
        ToolEnded("1", "services", label, duration_ms=250, is_error=False),
        TextChunk("All fine."),
        Done("All fine."),
    ]


def test_ask_stops_if_an_unexpected_tool_appears(monkeypatch):
    message = failure_message(
        monkeypatch, init([*EXPECTED_TOOLS, "Bash"]), result(result="never shown")
    )
    assert "Bash" in message


def test_not_logged_in_explains_what_to_do(monkeypatch):
    failed = AssistantMessage(content=[], model="m", error="authentication_failed")
    message = failure_message(monkeypatch, failed, result(is_error=True, result="Not logged in"))
    assert "Not logged in" in message
    assert "/login" in message


def test_offline_is_explained(monkeypatch):
    failure = {"is_error": True, "result": "API Error", "terminal_reason": "api_error"}
    assert "needs an internet connection" in failure_message(monkeypatch, result(**failure))
    overloaded = failure_message(monkeypatch, result(**failure, api_error_status=529))
    assert "internet" not in overloaded


def test_sdk_errors_become_error_events(monkeypatch):
    too_many = result(is_error=True, subtype="error_max_turns", errors=["Too many turns"])
    assert "Too many turns" in failure_message(monkeypatch, too_many)
    missing = CLINotFoundError("Claude Code not found")
    assert "not found" in failure_message(monkeypatch, missing)
