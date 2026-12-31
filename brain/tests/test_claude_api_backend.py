"""The backend for the user's own API key, tested against a small stand-in for the Claude API."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from test_prompts import APPROVAL

from tuxly_brain import server
from tuxly_brain.backends import (
    Done,
    Failed,
    TextChunk,
    ToolEnded,
    ToolStarted,
    Usage,
    base,
    claude_api,
    claude_key,
    event_to_dict,
)
from tuxly_brain.backends.claude_api import ClaudeApiBackend
from tuxly_brain.backends.conversation import Conversation
from tuxly_brain.prompts import load_system_prompt
from tuxly_brain.tools import TOOLS, Plan

# Put together here, so that no scanner takes it for a real one.
KEY = "-".join(["sk", "ant", "made", "up", "0123456789abcdef"])
USAGE = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 2_000,
    "cache_read_input_tokens": 300,
    "output_tokens": 1,
}


def start():
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": USAGE,
    }
    return {"type": "message_start", "message": message}


def block(index, content, *deltas):
    return [
        {"type": "content_block_start", "index": index, "content_block": content},
        *({"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas),
        {"type": "content_block_stop", "index": index},
    ]


def said(index, *parts):
    deltas = [{"type": "text_delta", "text": part} for part in parts]
    return block(index, {"type": "text", "text": ""}, *deltas)


def wanted(index, name, arguments, *, broken=None):
    """A tool call. Its arguments arrive in two pieces, as they do from the API."""
    written = json.dumps(arguments) if broken is None else broken
    half = len(written) // 2
    deltas = [
        {"type": "input_json_delta", "partial_json": part}
        for part in (written[:half], written[half:])
    ]
    call = {"type": "tool_use", "id": f"toolu_{index}", "name": name, "input": {}}
    return block(index, call, *deltas)


def end(reason, **more):
    delta = {"stop_reason": reason, "stop_sequence": None, **more}
    return [
        {"type": "message_delta", "delta": delta, "usage": {"output_tokens": 50}},
        {"type": "message_stop"},
    ]


def text(*parts):
    return [start(), *said(0, *parts), *end("end_turn")]


def calls(*pairs):
    blocks = [event for index, pair in enumerate(pairs) for event in wanted(index, *pair)]
    return [start(), *blocks, *end("tool_use")]


def problem(status, kind, message="Something is wrong.", code=None, **headers):
    error = {"type": kind, "message": message}
    if code:
        error["details"] = {"error_code": code}
    return status, {"type": "error", "error": error, "request_id": "req_1"}, headers


class FakeClaude:
    """Plays back replies to /v1/messages and records what it was sent.

    A reply is a list of events, an error from `problem`, or a function that writes the answer.
    """

    def __init__(self):
        self.replies = []
        self.requests = []
        self.headers = []
        self.paths = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                fake.paths.append(self.path)
                fake.headers.append(dict(self.headers))
                fake.requests.append(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                reply = fake.replies.pop(0)
                if callable(reply):
                    reply(self)
                elif isinstance(reply, tuple):
                    status, body, headers = reply
                    self.reply_with(status, body, headers)
                else:
                    self.start()
                    self.send_events(reply)
                    self.wfile.write(b"0\r\n\r\n")

            def reply_with(self, status, data, headers):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def start(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

            def send_events(self, events):
                for event in events:
                    line = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                self.wfile.flush()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(claude_api, "RETRY_WAITS", (0.01, 0.01))
    monkeypatch.delenv("TUXLY_API_MODEL", raising=False)


@pytest.fixture
def fake(monkeypatch):
    server = FakeClaude()
    monkeypatch.setattr(claude_api, "ADDRESS", server.address)
    yield server
    server.close()


def confirmed(key=KEY):
    """A backend whose user has read what is sent and what it costs."""
    backend = ClaudeApiBackend(key)
    backend.confirm(backend.notice.id)
    return backend


def ask(question="q", chat=None, approve=None, key=KEY):
    async def collect():
        backend = confirmed(key)
        return [event async for event in backend.ask(question, approve, chat)]

    return asyncio.run(asyncio.wait_for(collect(), 20))


def failure(**kwargs):
    *_, event = ask(**kwargs)
    assert isinstance(event, Failed)
    return event


# Answers and tools


def test_text_arrives_in_parts_and_then_as_the_answer(fake):
    fake.replies = [text("Your disk ", "is fine.")]
    assert ask() == [
        TextChunk("Your disk "),
        TextChunk("is fine."),
        Done("Your disk is fine."),
    ]
    assert fake.paths == ["/v1/messages"]


def test_the_request(fake):
    fake.replies = [text("ok")]
    ask("how full are my disks?")
    [request] = fake.requests
    assert request["model"] == "claude-opus-5-6"
    assert request["messages"] == [{"role": "user", "content": "how full are my disks?"}]
    [instructions] = request["system"]
    assert instructions["text"] == load_system_prompt()
    assert APPROVAL in instructions["text"]
    # What is the same for every question is read from the cache, and so is every earlier step.
    assert instructions["cache_control"] == request["cache_control"] == {"type": "ephemeral"}
    # The current models refuse these.
    assert not {"temperature", "top_p", "top_k", "tool_choice", "thinking"} & set(request)


def test_the_model_gets_every_tool_and_nothing_else(fake):
    fake.replies = [text("ok")]
    ask()
    assert fake.requests[0]["tools"] == [
        {"name": name, "description": tool.description, "input_schema": tool.input_schema}
        for name, tool in TOOLS.items()
    ]


def test_another_model_can_be_chosen(fake, monkeypatch):
    monkeypatch.setenv("TUXLY_API_MODEL", " claude-haiku-5-5 ")
    fake.replies = [text("ok")]
    ask()
    assert fake.requests[0]["model"] == "claude-haiku-5-5"


def test_tools_run_and_their_results_go_back_to_the_model(fake, commands):
    commands.reply("systemctl", stdout="nginx.service failed")
    thought = block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "signature_delta", "signature": "c2lnbmVk"},
    )
    first = [
        start(),
        *thought,
        *said(1, "Let me look."),
        *wanted(2, "services", {}),
        *wanted(3, "recent_logs", {"lines": "many"}),
        *end("tool_use"),
    ]
    fake.replies = [first, text("nginx failed.")]
    before, started, ended, second_started, second_ended, _, done = ask("what is broken?")
    tool = TOOLS["services"]
    assert before == TextChunk("Let me look.")
    assert started == ToolStarted("toolu_2", "services", tool.progress)
    assert (ended.id, ended.label, ended.is_error) == ("toolu_2", tool.finished, False)
    assert isinstance(second_started, ToolStarted)
    assert isinstance(second_ended, ToolEnded) and second_ended.is_error
    # Only the last text is the answer.
    assert done == Done("nginx failed.")

    question, reply, results = fake.requests[1]["messages"]
    assert question == fake.requests[0]["messages"][0]
    # The API refuses thinking that was changed or left out.
    assert reply["role"] == "assistant"
    assert reply["content"] == [
        {"type": "thinking", "thinking": "", "signature": "c2lnbmVk"},
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "toolu_2", "name": "services", "input": {}},
        {"type": "tool_use", "id": "toolu_3", "name": "recent_logs", "input": {"lines": "many"}},
    ]
    # All results are in one message.
    assert results["role"] == "user"
    good, bad = results["content"]
    assert (good["tool_use_id"], good["is_error"]) == ("toolu_2", False)
    assert "nginx.service failed" in good["content"]
    assert (bad["tool_use_id"], bad["is_error"]) == ("toolu_3", True)
    assert "lines must be" in bad["content"]


@pytest.mark.parametrize(
    "name, arguments, expected",
    [
        ("format_disk", {}, "There is no tool called"),
        ("recent_logs", {"rows": 5}, "Unknown arguments"),
        ("run_readonly", {"command": "rm", "arguments": ["-rf", "/"]}, "not on Tuxly's list"),
    ],
)
def test_the_registry_refuses_bad_calls(fake, commands, name, arguments, expected):
    fake.replies = [calls((name, arguments)), text("ok")]
    ended = ask()[1]
    assert ended.is_error
    assert expected in fake.requests[1]["messages"][2]["content"][0]["content"]
    assert commands.calls == []


def test_follow_ups_and_secrets_in_results(fake, commands):
    commands.reply("systemctl", stdout="password=hunter2")
    chat = Conversation()
    fake.replies = [calls(("services", {})), text("All fine."), text("Yes.")]
    ask("is all well?", chat)
    ask("sure?", chat)
    prompt = fake.requests[2]["messages"][0]["content"]
    assert "is all well?" in prompt and "All fine." in prompt and prompt.endswith("sure?")
    assert fake.requests[2]["system"][0]["text"] == load_system_prompt(chat=True)
    assert "hunter2" not in json.dumps(fake.requests)


def test_the_answer_lists_the_project_files_that_were_read(fake, home):
    (home / "shop").mkdir()
    (home / "shop" / "package.json").write_text('{"name": "shop"}')
    fake.replies = [calls(("read_project", {"path": "~/shop"})), text("It is a shop.")]
    *_, done = ask("What is ~/shop?")
    assert done.answer.startswith("It is a shop.\n\nFiles that Tuxly read for this answer:")
    assert "package.json" in done.answer


def test_a_model_that_never_answers_is_stopped(fake, commands, monkeypatch):
    monkeypatch.setattr(claude_api, "MAX_STEPS", 3)
    fake.replies = [calls(("services", {}))] * 5
    assert failure() == Failed(claude_api.TOO_MANY_STEPS)
    assert len(fake.requests) == 3


# Changes


@pytest.mark.parametrize("answer", [True, False, "yes", None])
def test_a_change_needs_approval(fake, helper_requests, answer):
    arguments = {"operation": "restart", "service": "cups", "reason": "It hangs."}
    shown = []

    async def approve(change):
        shown.append(change.command)
        return answer

    fake.replies = [calls(("change_service", arguments)), text("ok")]
    ask(approve=None if answer is None else approve)
    assert len(shown) == (0 if answer is None else 1)
    # Only a real True counts.
    assert len(helper_requests) == (1 if answer is True else 0)
    [result] = fake.requests[1]["messages"][2]["content"]
    assert result["is_error"] == (answer is not True)


def test_changes_are_asked_about_one_at_a_time(fake, home):
    waiting = []
    most = 0

    async def approve(change):
        nonlocal most
        waiting.append(change)
        most = max(most, len(waiting))
        await asyncio.sleep(0.01)
        waiting.pop()
        return False

    folders = [
        ("create_folder", {"path": str(home / name), "reason": "You asked."}) for name in "ab"
    ]
    fake.replies = [calls(*folders), text("ok")]
    ask(approve=approve)
    assert most == 1
    assert list(home.iterdir()) == []


def test_a_plan_with_an_approved_and_a_denied_step(fake, home):
    steps = [
        {"tool": "create_folder", "arguments": {"path": f"~/{name}", "reason": "x"}}
        for name in ("one", "two", "three")
    ]
    shown = []

    async def approve(change):
        shown.append(change)
        return isinstance(change, Plan) or change.command.endswith("one")

    fake.replies = [calls(("run_plan", {"goal": "Folders", "steps": steps})), text("ok")]
    ask(approve=approve)
    assert isinstance(shown[0], Plan)
    assert [change.command.split("/")[-1] for change in shown[1:]] == ["one", "two"]
    assert [folder.name for folder in home.iterdir()] == ["one"]
    assert "said no" in fake.requests[1]["messages"][2]["content"][0]["content"]


# How a reply can end


@pytest.mark.parametrize(
    "reason, expected",
    [
        ("max_tokens", claude_api.CUT_OFF),
        ("model_context_window_exceeded", claude_api.TOO_LARGE),
        ("refusal", claude_api.DECLINED),
        ("something_new", claude_api.UNREADABLE),
    ],
)
def test_a_tool_call_in_an_unfinished_reply_is_never_run(fake, home, reason, expected):
    async def approve(change):
        raise AssertionError("a change was offered")

    arguments = {"path": str(home / "a"), "reason": "You asked."}
    blocks = wanted(1, "create_folder", arguments)
    fake.replies = [[start(), *said(0, "First"), *blocks, *end(reason)]]
    first, last = ask(approve=approve)
    assert first == TextChunk("First")
    assert isinstance(last, Failed) and last.message.startswith(expected)


def test_a_refusal_says_why(fake):
    details = {"type": "refusal", "category": "cyber", "explanation": "This could do harm."}
    fake.replies = [[start(), *end("refusal", stop_details=details)]]
    assert failure().message == f"{claude_api.DECLINED}\nDetails: This could do harm."


def test_an_empty_answer(fake):
    fake.replies = [[start(), *end("end_turn")]]
    assert failure() == Failed(claude_api.NO_ANSWER)


def test_a_tool_call_that_is_not_json(fake, commands):
    fake.replies = [[start(), *wanted(0, "services", {}, broken="}{ nonsense"), *end("tool_use")]]
    assert failure() == Failed(claude_api.UNREADABLE)
    assert commands.calls == []


# Problems


@pytest.mark.parametrize(
    "reply, expected, kind",
    [
        (problem(401, "authentication_error"), claude_api.NOT_ACCEPTED, "key"),
        (problem(402, "billing_error"), claude_api.NO_CREDIT, "other"),
        (problem(403, "permission_error"), claude_api.NOT_ALLOWED, "other"),
        (problem(404, "not_found_error"), "Your Claude API account can't use the model", "other"),
        (problem(413, "request_too_large"), claude_api.TOO_LARGE, "other"),
        (problem(400, "invalid_request_error"), claude_api.REFUSED, "other"),
        (
            problem(429, "rate_limit_error", code="enforced_spend_limit_reached"),
            claude_api.SPENDING_LIMIT,
            "other",
        ),
    ],
)
def test_problems_that_waiting_does_not_solve(fake, reply, expected, kind):
    fake.replies = [reply]
    failed = failure()
    assert failed.message.startswith(expected)
    assert failed.message.endswith("\nDetails: Something is wrong.")
    assert failed.kind == kind
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    "seconds, expected",
    [
        ("45", "Wait 45 seconds, then"),
        ("300", "Wait 5 minutes, then"),
        ("7200", "Wait 2 hours, then"),
        ("soon", "Wait a minute, then"),
        ("nan", "Wait a minute, then"),
    ],
)
def test_a_long_wait_is_left_to_the_user(fake, seconds, expected):
    fake.replies = [problem(429, "rate_limit_error", retry_after=seconds)]
    started = time.monotonic()
    assert expected in failure().message
    assert time.monotonic() - started < 5
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    "reply",
    [
        problem(429, "rate_limit_error", retry_after="0.01"),
        problem(500, "api_error"),
        problem(529, "overloaded_error"),
        [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}],
        lambda handler: handler.connection.shutdown(socket.SHUT_RDWR),
    ],
)
def test_short_problems_are_tried_again(fake, reply):
    fake.replies = [reply, reply, text("ok")]
    assert ask()[-1] == Done("ok")
    fake.replies = [reply] * 3
    failure()
    assert fake.replies == []


def test_the_api_can_say_not_to_try_again(fake):
    fake.replies = [problem(500, "api_error", x_should_retry="false")]
    assert failure().message.startswith(claude_api.TROUBLE)
    assert len(fake.requests) == 1


def test_no_connection():
    # The address from conftest.py, where nothing listens.
    failed = failure()
    assert failed.kind == "offline"
    assert failed.message.startswith("Could not reach the online model")
    assert "--offline" in failed.message


def cut_off(handler):
    handler.start()
    handler.send_events([start(), *said(0, "Your disk")])
    handler.close_connection = True


def ended_early(handler):
    cut_off(handler)
    handler.wfile.write(b"0\r\n\r\n")


@pytest.mark.parametrize("reply", [cut_off, ended_early])
def test_a_connection_lost_in_the_middle(fake, reply):
    fake.replies = [reply]
    first, last = ask()
    assert first == TextChunk("Your disk")
    assert last.message.startswith(claude_api.LOST)
    assert last.kind == "offline"
    # Otherwise the same words would appear twice, and be charged twice.
    assert len(fake.requests) == 1


def test_a_problem_in_the_middle(fake):
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    fake.replies = [[start(), *said(0, "Your disk"), error]]
    assert failure().message == f"{claude_api.TROUBLE}\nDetails: Overloaded"
    assert len(fake.requests) == 1


def test_a_change_is_not_made_again_when_the_connection_is_lost_after_it(fake, home):
    async def approve(change):
        return True

    arguments = {"path": str(home / "a"), "reason": "You asked."}
    chat = Conversation()
    fake.replies = [calls(("create_folder", arguments)), cut_off, text("It is there.")]
    assert isinstance(ask("make a", chat, approve)[-1], Failed)
    assert (home / "a").is_dir()
    # The next question knows what was done.
    ask("and now?", chat, approve)
    assert "create_folder" in fake.requests[2]["messages"][0]["content"]


def test_stop_ends_the_request(fake):
    gone = threading.Event()

    def slow(handler):
        handler.start()
        handler.send_events([start(), *said(0, "Your")])
        try:
            while True:
                handler.send_events([{"type": "ping"}])
                time.sleep(0.01)
        except OSError:
            gone.set()

    chat = Conversation()

    async def stop_after_the_first_words():
        got_text = asyncio.Event()

        async def run():
            async for event in confirmed().ask("q", conversation=chat):
                if isinstance(event, TextChunk):
                    got_text.set()

        task = asyncio.create_task(run())
        await asyncio.wait_for(got_text.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    fake.replies = [slow]
    asyncio.run(stop_after_the_first_words())
    assert gone.wait(10)
    # What was used until then is charged, so it counts.
    [used] = chat.turns[0].usage
    assert (used.input_tokens, used.complete) == (10, False)


# What the user has to know first


def test_nothing_is_sent_before_the_notice_is_confirmed(fake):
    backend = ClaudeApiBackend(KEY)
    chat = Conversation()

    async def questions():
        return [event async for event in backend.ask("q", conversation=chat)]

    for wrong in ("", "another", ClaudeApiBackend(KEY).notice.id):
        backend.confirm(wrong)
        [refused] = asyncio.run(questions())
        assert refused == Failed(base.NOTICE_OPEN)
    assert fake.requests == []
    assert chat.turns == []

    backend.confirm(backend.notice.id)
    fake.replies = [text("ok"), text("ok")]
    # Once is enough.
    assert asyncio.run(questions())[-1] == asyncio.run(questions())[-1] == Done("ok")


def test_the_notice_comes_before_the_mode_counts(fake):
    """In the window: choosing a mode works at once, but asks and confirms nothing."""
    word = "test-word"
    headers = {"Authorization": f"Bearer {word}"}
    backend = ClaudeApiBackend(KEY)
    fake.replies = [text("ok"), text("ok")]

    def answer(websocket, **more):
        websocket.send_json({"type": "ask", "question": "q", **more})
        while (event := websocket.receive_json())["type"] not in ("done", "error", "rejected"):
            pass
        return event

    with TestClient(server.create_app(backend, word), headers=headers) as client:
        assert client.patch("/settings", json={"mode": "expert"}).status_code == 200
        with client.websocket_connect(f"/chat?token={word}") as websocket:
            refused = answer(websocket, mode="expert")
            assert refused == {"type": "rejected", "message": base.NOTICE_OPEN}
            assert fake.requests == []
            client.post(f"/notice/{backend.notice.id}")
            assert answer(websocket)["type"] == answer(websocket, mode="beginner")["type"] == "done"
    sent = [request["system"][0]["text"] for request in fake.requests]
    assert sent == [load_system_prompt(chat=True, mode=mode) for mode in ("expert", "beginner")]


def test_the_notice_says_what_matters(monkeypatch):
    monkeypatch.setenv("TUXLY_API_MODEL", "claude-haiku-5-5")
    notice = ClaudeApiBackend(KEY).notice
    said = " ".join([notice.title, *(fact.text for fact in notice.facts)])
    for part in (
        "charged to your Claude API account",
        "claude-haiku-5-5",
        "Your questions",
        "log",
        "notes",
        "project",
    ):
        assert part in said


@pytest.mark.parametrize("key", [KEY, "made.up.key"])
def test_the_key_is_not_in_the_notice(monkeypatch, key):
    # The notice names the model, and someone can mix up the two variables.
    monkeypatch.setenv("TUXLY_API_MODEL", key)
    notice = str(ClaudeApiBackend(key).notice)
    assert key not in notice
    assert key[-8:] not in notice
    assert "[hidden], an online model" in notice


# Counting


def test_every_request_is_counted(fake, commands):
    chat = Conversation()
    fake.replies = [calls(("services", {})), text("ok"), problem(401, "authentication_error")]
    ask(chat=chat)
    ask(chat=chat)
    used = Usage(
        model="claude-opus-5-6",
        input_tokens=10,
        output_tokens=50,
        cache_write_tokens=2_000,
        cache_read_tokens=300,
        complete=True,
    )
    assert [turn.usage for turn in chat.turns] == [[used, used], []]
    # The model doesn't need to know.
    assert "tokens" not in fake.requests[2]["messages"][0]["content"]


# The key


def test_the_key_goes_to_the_api_and_nowhere_else(fake, commands, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:2")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "another")
    chat = Conversation()
    fake.replies = [
        calls(("services", {})),
        text("ok"),
        problem(401, "authentication_error", f"{KEY} is not a key"),
    ]
    events = [*ask(chat=chat), *ask(chat=chat)]
    assert KEY in str(fake.headers[0])
    assert "another" not in str(fake.headers)
    assert KEY not in json.dumps(fake.requests)
    assert KEY not in json.dumps([event_to_dict(event) for event in events])
    assert "[hidden] is not a key" in events[-1].message
    assert KEY not in str(chat.turns)
    assert KEY not in repr(vars(ClaudeApiBackend("other")))


def test_a_key_of_an_unknown_kind_is_hidden_too(fake):
    # The general rules for secrets don't know this one.
    fake.replies = [problem(400, "invalid_request_error", "made.up.key is wrong")]
    assert failure(key="made.up.key").message.endswith("Details: [hidden] is wrong")


def test_other_secrets_in_an_error_are_hidden(fake):
    other = "_".join(["ghp", "0123456789abcdefghij"])
    fake.replies = [problem(400, "invalid_request_error", f"{other} is wrong")]
    assert failure().message.endswith("Details: [hidden] is wrong")


@pytest.mark.parametrize("key", [f"{KEY}\nX-Other: 1", f"{KEY} {KEY}", f"{KEY}é", "“key”"])
def test_a_key_that_can_not_be_sent(fake, key):
    # The HTTP library would repeat the key in its error.
    failed = failure(key=key)
    assert failed == Failed(claude_api.UNUSABLE, "key")
    assert fake.requests == []


def test_the_key_is_in_no_log(fake, tmp_path):
    """Everything the program prints, with the most talkative setting of the SDK."""
    program = """
import logging, sys
logging.basicConfig(level=logging.DEBUG)
from tuxly_brain import cli
from tuxly_brain.backends import claude_api, claude_key
claude_api.ADDRESS = sys.argv[1]
claude_key.ENV_FILE = None
claude_api.RETRY_WAITS = ()
print(cli.main(["ask", "hello"]))
"""
    fake.replies = [problem(500, "api_error", f"{KEY} broke it")]
    environment = {
        **os.environ,
        "ANTHROPIC_API_KEY": KEY,
        "ANTHROPIC_LOG": "debug",
        "PATH": str(tmp_path),
        "HOME": str(tmp_path),
    }
    done = subprocess.run(
        [sys.executable, "-c", program, fake.address],
        capture_output=True,
        text=True,
        env=environment,
        timeout=60,
    )
    assert done.stdout.strip() == "1", done.stderr
    assert "DEBUG" in done.stderr
    assert KEY not in done.stdout + done.stderr


@pytest.mark.parametrize(
    "content, expected",
    [
        ("ANTHROPIC_API_KEY=abc", "abc"),
        ("OTHER=1\n export ANTHROPIC_API_KEY = 'abc' # mine\n", "abc"),
        ('ANTHROPIC_API_KEY="abc"\r\n', "abc"),
        ("ANTHROPIC_API_KEY=old\nANTHROPIC_API_KEY=abc", "abc"),
        ("ANTHROPIC_API_KEY=", ""),
        ("#ANTHROPIC_API_KEY=abc", ""),
        ("MY_ANTHROPIC_API_KEY=abc", ""),
        ("", ""),
    ],
)
def test_the_key_in_the_env_file(no_real_key, content, expected):
    no_real_key.write_text(content)
    no_real_key.chmod(0o600)
    assert claude_key.key_from_file() == (expected, "")


def test_the_key_is_taken_out_of_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", " from-environment ")
    assert claude_key.take_key() == "from-environment"
    assert claude_key.take_key() == ""


def test_an_env_file_that_can_not_be_read(no_real_key):
    assert claude_key.key_from_file() == ("", "")
    no_real_key.write_bytes(b"\xff\xfe")
    key, warning = claude_key.key_from_file()
    assert key == ""
    assert "isn't a text file" in warning
    no_real_key.unlink()
    no_real_key.mkdir()
    key, warning = claude_key.key_from_file()
    assert key == ""
    assert "can't be read" in warning


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o620])
def test_an_env_file_that_others_can_read(no_real_key, mode):
    no_real_key.write_text("ANTHROPIC_API_KEY=abc")
    no_real_key.chmod(mode)
    key, warning = claude_key.key_from_file()
    assert key == "abc"
    assert f"chmod 600 {no_real_key}" in warning
    assert "abc" not in warning.replace(str(no_real_key), "")
    # Without a key in it, it is none of Tuxly's business.
    no_real_key.write_text("OTHER=1")
    assert claude_key.key_from_file() == ("", "")


def test_the_env_file_of_another_project_is_not_used(tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    (other / ".env").write_text("ANTHROPIC_API_KEY=not-yours")
    monkeypatch.chdir(other)
    assert claude_key.key_from_file() == ("", "")


def test_git_ignores_the_env_file():
    root = claude_key._PROJECT
    done = subprocess.run(["git", "check-ignore", ".env"], cwd=root, capture_output=True, text=True)
    if done.returncode == 128:
        pytest.skip("not a git checkout")
    assert done.stdout.strip() == ".env"
