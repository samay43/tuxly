import asyncio
import dataclasses
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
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
from test_prompts import APPROVAL

from tuxly_brain.backends import Done, Failed, Request, TextChunk, ToolEnded, ToolStarted, agent_sdk
from tuxly_brain.backends.agent_sdk import AgentSdkBackend, build_options
from tuxly_brain.prompts import load_system_prompt
from tuxly_brain.tools import TOOLS, use_tool

EXPECTED_TOOLS = {
    "mcp__tuxly__add_note",
    "mcp__tuxly__add_vendor_repository",
    "mcp__tuxly__change_service",
    "mcp__tuxly__clone_repository",
    "mcp__tuxly__create_folder",
    "mcp__tuxly__developer_packages",
    "mcp__tuxly__disk_health",
    "mcp__tuxly__disk_usage",
    "mcp__tuxly__disks_and_partitions",
    "mcp__tuxly__download_file",
    "mcp__tuxly__edit_config_file",
    "mcp__tuxly__find_alternative",
    "mcp__tuxly__fix_hardware",
    "mcp__tuxly__flatpak_app",
    "mcp__tuxly__hardware_status",
    "mcp__tuxly__largest_files",
    "mcp__tuxly__largest_folders",
    "mcp__tuxly__list_folder",
    "mcp__tuxly__machine_profile",
    "mcp__tuxly__maintenance",
    "mcp__tuxly__maintenance_check",
    "mcp__tuxly__network_status",
    "mcp__tuxly__read_config_file",
    "mcp__tuxly__read_project",
    "mcp__tuxly__recall_memory",
    "mcp__tuxly__recent_logs",
    "mcp__tuxly__run_plan",
    "mcp__tuxly__run_readonly",
    "mcp__tuxly__find_software",
    "mcp__tuxly__services",
    "mcp__tuxly__set_preference",
    "mcp__tuxly__system_overview",
    "mcp__tuxly__system_packages",
}

REQUEST = Request(prompt="hi", system_prompt=load_system_prompt(), run_tool=use_tool)


def test_options_turn_off_everything_but_our_tools(tmp_path):
    options = build_options(str(tmp_path), REQUEST)
    assert options.tools == []
    assert set(options.allowed_tools) == EXPECTED_TOOLS
    assert list(options.mcp_servers) == ["tuxly"]
    assert options.strict_mcp_config is True
    assert options.permission_mode == "dontAsk"
    assert options.setting_sources == []
    assert options.skills == []
    assert options.verbatim_prompts is True


def test_options_use_only_our_instructions(tmp_path):
    options = build_options(str(tmp_path), REQUEST)
    # A plain string replaces the SDK's prompt. A preset would be a dict.
    assert options.system_prompt == load_system_prompt()
    assert APPROVAL in options.system_prompt
    assert options.setting_sources == []
    assert options.add_dirs == []


@pytest.fixture
def fake_api():
    """A local stand-in for the model's API. It records requests and answers with an error."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"type": "error", "error": {"type": "invalid_request_error"}}')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", requests
    server.shutdown()
    server.server_close()


def test_sdk_really_sends_only_our_instructions(tmp_path, monkeypatch, fake_api):
    """Read what the real SDK sends, with instruction files placed where it could find them."""
    address, requests = fake_api
    home, project = tmp_path / "home", tmp_path / "project"
    for folder in (home / ".claude", project / ".claude"):
        folder.mkdir(parents=True)
        (folder / "CLAUDE.md").write_text("PLANTED")
        (folder / "settings.json").write_text('{"outputStyle": "PLANTED", "language": "PLANTED"}')
    (project / "CLAUDE.md").write_text("PLANTED")
    (project / "CLAUDE.local.md").write_text("PLANTED")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")

    options = build_options(str(project), REQUEST)
    env = {**options.env, "ANTHROPIC_BASE_URL": address, "ANTHROPIC_API_KEY": "fake"}
    options = dataclasses.replace(options, env=env)

    async def send():
        async for _ in query(prompt="hi", options=options):
            pass

    # The fake API always answers with an error, which the SDK raises.
    with pytest.raises(Exception, match="API Error"):
        asyncio.run(asyncio.wait_for(send(), 60))

    chats = [request for request in requests if "messages" in request]
    assert chats
    for chat in chats:
        assert "PLANTED" not in json.dumps(chat)
        texts = [block["text"] for block in chat["system"]]
        assert load_system_prompt().strip() in texts[-1]
        # Apart from ours there are only a version header and one line that names the SDK.
        assert all(len(text) < 200 for text in texts[:-1])
        assert len(texts[-1]) < len(load_system_prompt()) + 50


@pytest.fixture
def fake_model():
    """A stand-in for the model's API that creates a folder and then says it is done."""
    seen = []

    def answer(messages):
        blocks = [block for message in messages for block in message["content"]]
        results = [block for block in blocks if isinstance(block, dict) and "tool_use_id" in block]
        if results:
            seen.extend(results)
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "Finished."}
        else:
            name = "mcp__tuxly__create_folder"
            block = {"type": "tool_use", "id": "1", "name": name, "input": {}}
            arguments = json.dumps({"path": "~/made", "reason": "You asked."})
            delta = {"type": "input_json_delta", "partial_json": arguments}
        usage = {"input_tokens": 1, "output_tokens": 1}
        message = {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": []}
        reason = {"stop_reason": "end_turn" if results else "tool_use"}
        yield {"type": "message_start", "message": {**message, "usage": usage}}
        yield {"type": "content_block_start", "index": 0, "content_block": block}
        yield {"type": "content_block_delta", "index": 0, "delta": delta}
        yield {"type": "content_block_stop", "index": 0}
        yield {"type": "message_delta", "delta": reason, "usage": usage}
        yield {"type": "message_stop"}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200 if request.get("stream") else 404)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in answer(request["messages"]) if request.get("stream") else ():
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()
    server.server_close()


def test_the_real_sdk_waits_for_a_slow_decision(monkeypatch, home, fake_model):
    """Even if the user's own settings give up on tools, or answer the model before they finish."""
    address, seen = fake_model
    for name in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "ANTHROPIC_BASE_URL": address,
        "ANTHROPIC_API_KEY": "fake",
        "CLAUDE_CONFIG_DIR": str(home / ".config"),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "MCP_TOOL_TIMEOUT": "1000",
        "CLAUDE_AUTO_BACKGROUND_TASKS": "1",
        "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS": "1000",
    }.items():
        monkeypatch.setenv(name, value)

    async def think_first(change):
        await asyncio.sleep(2.5)
        assert not (home / "made").exists()
        return True

    async def collect():
        return [event async for event in AgentSdkBackend().ask("make it", think_first)]

    events = asyncio.run(asyncio.wait_for(collect(), 60))
    [ended] = [event for event in events if isinstance(event, ToolEnded)]
    assert not ended.is_error
    assert ended.duration_ms >= 2500
    assert "Created ~/made." in json.dumps(seen[0])
    assert (home / "made").is_dir()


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
        messages = query(prompt="hi", options=build_options(str(tmp_path), REQUEST))
        try:
            async for message in messages:
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    return message.data["tools"]
        finally:
            await messages.aclose()

    assert set(asyncio.run(asyncio.wait_for(announced_tools(), 60))) == EXPECTED_TOOLS


def test_handler_passes_results_and_errors_through(commands):
    commands.reply("systemctl", stdout="")
    good = asyncio.run(agent_sdk._sdk_tool(TOOLS["services"], use_tool).handler({}))
    assert good["is_error"] is False
    assert "No failed services." in good["content"][0]["text"]

    bad = asyncio.run(agent_sdk._sdk_tool(TOOLS["recent_logs"], use_tool).handler({"lines": 0}))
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


def failure(monkeypatch, *messages):
    [event] = ask(monkeypatch, *messages)
    assert isinstance(event, Failed)
    return event


def failure_message(monkeypatch, *messages):
    return failure(monkeypatch, *messages).message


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
    tool = TOOLS["services"]
    assert events == [
        TextChunk("Let me "),
        TextChunk("look."),
        ToolStarted("1", "services", tool.progress),
        ToolEnded("1", "services", tool.finished, duration_ms=250, is_error=False),
        TextChunk("All fine."),
        Done("All fine."),
    ]


def test_a_failed_tool_is_not_shown_as_done(monkeypatch):
    use = ToolUseBlock(id="1", name="mcp__tuxly__services", input={})
    events = ask(
        monkeypatch,
        init(sorted(EXPECTED_TOOLS)),
        AssistantMessage(content=[use], model="m"),
        UserMessage(content=[ToolResultBlock(tool_use_id="1", content="no", is_error=True)]),
        result(result="Sorry."),
    )
    [ended] = [event for event in events if isinstance(event, ToolEnded)]
    assert ended.is_error
    assert ended.label == TOOLS["services"].progress


def test_failures_say_what_kind_they_are(monkeypatch):
    failed = AssistantMessage(content=[], model="m", error="authentication_failed")
    api_error = {"is_error": True, "result": "API Error", "terminal_reason": "api_error"}
    assert failure(monkeypatch, failed, result(is_error=True, result="No")).kind == "login"
    assert failure(monkeypatch, result(**api_error)).kind == "offline"
    assert failure(monkeypatch, result(**api_error, api_error_status=529)).kind == "other"
    assert failure(monkeypatch, init(["Bash"]), result(result="never shown")).kind == "internal"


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
    assert failure_message(monkeypatch, missing) == agent_sdk.CLAUDE_MISSING
