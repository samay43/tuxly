import asyncio
import json
import subprocess
import sys

import httpx2
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from tuxly_brain import server
from tuxly_brain.backends import (
    Backend,
    BackendError,
    Done,
    Fact,
    Notice,
    TextChunk,
    ToolEnded,
    ToolStarted,
)
from tuxly_brain.backends.base import NOTICE_OPEN
from tuxly_brain.tools import ToolFailed, memory_store

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CHAT = f"/chat?token={TOKEN}"
LABEL = "checking disk usage"
FINISHED = "checked disk usage"


class ScriptedBackend(Backend):
    """Plays a fixed script chosen by the question, and calls no model."""

    def __init__(self):
        self.questions = []
        self.requests = []
        self.cancelled = False

    async def _events(self, request):
        question = request.prompt
        self.questions.append(question)
        self.requests.append(request)
        yield TextChunk("Hello")
        match question:
            case "offline":
                raise BackendError("No internet connection.", "offline")
            case "crash":
                raise RuntimeError("secret detail")
            case "slow":
                try:
                    await asyncio.Event().wait()
                finally:
                    self.cancelled = True
                    # Like the real SDK, which takes a while to close and can fail doing so.
                    await asyncio.sleep(0.05)
                    raise RuntimeError("closing failed")
        yield ToolStarted("1", "disk_usage", LABEL)
        yield ToolEnded("1", "disk_usage", FINISHED, duration_ms=5, is_error=False)
        yield Done("Hello")
        if question == "slow cleanup":
            await asyncio.sleep(0.05)


@pytest.fixture
def backend():
    return ScriptedBackend()


@pytest.fixture
def client(backend):
    with TestClient(server.create_app(backend, TOKEN)) as client:
        yield client


def ask(websocket, question):
    websocket.send_json({"type": "ask", "question": question})


def receive_until_end(websocket):
    events = [websocket.receive_json()]
    while events[-1]["type"] not in ("done", "error", "stopped", "rejected"):
        events.append(websocket.receive_json())
    return events


def test_events_arrive_in_order(client):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "hi")
        assert receive_until_end(websocket) == [
            {"type": "text", "text": "Hello"},
            {
                "type": "tool_start",
                "id": "1",
                "name": "disk_usage",
                "label": LABEL,
                "makes_changes": False,
            },
            {
                "type": "tool_end",
                "id": "1",
                "name": "disk_usage",
                "label": FINISHED,
                "duration_ms": 5,
                "is_error": False,
                "makes_changes": False,
            },
            {"type": "done", "answer": "Hello"},
        ]


def test_stop_cancels_the_answer_and_the_chat_continues(client, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "slow")
        assert websocket.receive_json()["type"] == "text"
        websocket.send_json({"type": "stop"})
        assert websocket.receive_json() == {"type": "stopped"}
        ask(websocket, "hi")
        events = receive_until_end(websocket)
        assert [event["type"] for event in events] == ["text", "tool_start", "tool_end", "done"]
        assert backend.cancelled


def test_stop_with_nothing_running_is_ignored(client):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "stop"})
        ask(websocket, "hi")
        assert websocket.receive_json()["type"] == "text"


def test_a_question_right_after_done_is_accepted(client):
    with client.websocket_connect(CHAT) as websocket:
        for _ in range(2):
            ask(websocket, "slow cleanup")
            assert receive_until_end(websocket)[-1]["type"] == "done"


def test_disconnecting_cancels_the_answer(client, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "slow")
        websocket.receive_json()
    assert backend.cancelled


def test_backend_errors_become_error_events(client):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "offline")
        assert receive_until_end(websocket)[-1] == {
            "type": "error",
            "message": "No internet connection.",
            "kind": "offline",
        }


def test_unexpected_errors_hide_the_details(client):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "crash")
        assert receive_until_end(websocket)[-1] == {
            "type": "error",
            "message": server.INTERNAL_ERROR,
            "kind": "internal",
        }


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"type": "ask"}',
        '{"type": "ask", "question": "  "}',
        '{"type": "ask", "question": 5}',
        '{"type": "run", "command": "ls"}',
        json.dumps({"type": "ask", "question": "x" * (server.MAX_QUESTION_LENGTH + 1)}),
    ],
)
def test_bad_messages_are_rejected_without_asking(client, backend, text):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_text(text)
        assert websocket.receive_json()["type"] == "rejected"
        websocket.send_bytes(b"\x00")
        assert websocket.receive_json()["type"] == "rejected"
    assert backend.questions == []


def test_a_second_question_is_rejected_while_answering(client, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "slow")
        websocket.receive_json()
        ask(websocket, "hi")
        assert websocket.receive_json()["type"] == "rejected"
    assert backend.questions == ["slow"]


def test_system_returns_data_without_the_model(client, backend, commands):
    commands.reply("free", stdout="Mem: 2000 500 1500")
    response = client.get("/system", headers=AUTH)
    assert response.status_code == 200
    parts = {"distribution", "kernel", "cpu", "memory", "filesystems", "network"}
    assert set(response.json()) == parts
    assert response.json()["memory"] == {"total_bytes": 2000, "used_bytes": 500}
    assert backend.questions == []


def test_health(client):
    assert client.get("/health", headers=AUTH).json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/health", "/system", "/unknown", "/docs", "/openapi.json"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": "Bearer "},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer é".encode()},
    ],
)
def test_requests_without_the_right_token_are_rejected(client, commands, path, headers):
    assert client.get(path, headers=headers).status_code == 401
    # Only the WebSocket takes the token from the address.
    assert client.get(f"{path}?token={TOKEN}", headers=headers).status_code == 401
    assert commands.calls == []


@pytest.mark.parametrize("path", ["/chat", "/chat?token=", "/chat?token=wrong"])
def test_websocket_without_the_right_token_is_rejected(client, path):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
        pass


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.com",
        "http://localhost",
        "http://localhost:5173",
        "http://127.0.0.1:1420",
        "null",
        "",
    ],
)
def test_other_origins_are_rejected_even_with_the_token(client, origin):
    headers = {"Origin": origin}
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(CHAT, headers=headers):
        pass
    assert client.get("/health", headers={**AUTH, **headers}).status_code == 403


@pytest.mark.parametrize("window", ["tauri://localhost", "http://localhost:1420"])
def test_the_window_can_connect(client, window):
    origin = {"Origin": window}
    with client.websocket_connect(CHAT, headers=origin) as websocket:
        ask(websocket, "hi")
        assert receive_until_end(websocket)[-1]["type"] == "done"
    response = client.get("/health", headers={**AUTH, **origin})
    assert response.headers["access-control-allow-origin"] == window
    preflight = {"Access-Control-Request-Method": "GET"}
    preflight["Access-Control-Request-Headers"] = "authorization"
    assert client.options("/system", headers={**origin, **preflight}).status_code == 200
    change = {"Access-Control-Request-Method": "PATCH"}
    change["Access-Control-Request-Headers"] = "authorization, content-type"
    assert client.options("/settings", headers={**origin, **change}).status_code == 200
    confirm = {**origin, **preflight, "Access-Control-Request-Method": "POST"}
    assert client.options("/notice/x", headers=confirm).status_code == 200
    preflight["Origin"] = "https://example.com"
    assert client.options("/system", headers=preflight).status_code == 400


def test_no_answer_before_the_notice_is_confirmed(client, backend):
    assert client.get("/notice", headers=AUTH).json() == {"notice": None}

    backend.notice = Notice("It costs money", (Fact("How much", "A lot"),))
    shown = client.get("/notice", headers=AUTH).json()["notice"]
    assert shown == {
        "id": backend.notice.id,
        "title": "It costs money",
        "facts": [{"label": "How much", "text": "A lot"}],
    }
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "hi")
        assert receive_until_end(websocket) == [{"type": "rejected", "message": NOTICE_OPEN}]
        # Not without the token, and not for another text than the one that was shown.
        assert client.post(f"/notice/{shown['id']}").status_code == 401
        assert client.post("/notice/another", headers=AUTH).json() == {"notice": shown}
        ask(websocket, "hi")
        assert receive_until_end(websocket)[-1]["type"] == "rejected"
        assert backend.questions == []

        for _ in range(2):
            confirmed = client.post(f"/notice/{shown['id']}", headers=AUTH)
            assert confirmed.json() == {"notice": None}
        ask(websocket, "hi")
        assert receive_until_end(websocket)[-1]["type"] == "done"
    assert client.get("/notice", headers=AUTH).json() == {"notice": None}


def test_listens_on_localhost_only():
    with server.open_socket() as sock:
        assert sock.getsockname()[0] == "127.0.0.1"


def test_the_real_server():
    """Start `tuxly serve` itself. It asks no question, so it calls no model."""
    command = [
        sys.executable,
        "-c",
        "import sys; from tuxly_brain.cli import main; sys.exit(main())",
    ]
    process = subprocess.Popen(
        [*command, "serve"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        ready = json.loads(process.stdout.readline())
        assert ready["event"] == "ready"
        assert ready["host"] == "127.0.0.1"
        address = f"127.0.0.1:{ready['port']}"
        auth = {"Authorization": f"Bearer {ready['token']}"}
        health = httpx2.get(f"http://{address}/health", headers=auth, timeout=20)
        assert health.status_code == 200
        with pytest.raises(InvalidStatus) as refused:
            connect(f"ws://{address}/chat?token=wrong")
        assert refused.value.response.status_code == 403
        with connect(f"ws://{address}/chat?token={ready['token']}") as websocket:
            websocket.send("not json")
            assert json.loads(websocket.recv(timeout=10))["type"] == "rejected"
    finally:
        process.terminate()
        _, errors = process.communicate(timeout=20)
    assert ready["token"] not in errors


def questions_seen(backend):
    """The questions, with those before them in the same chat."""
    seen = []
    for prompt in backend.questions:
        earlier = [
            json.loads(line)["person"]
            for line in prompt.splitlines()
            if line.startswith('{"person"')
        ]
        seen.append([*earlier, prompt.rsplit("\n", 1)[-1]])
    return seen


def test_a_chat_continues_over_several_connections(client, backend):
    def send(question, **fields):
        with client.websocket_connect(CHAT) as websocket:
            websocket.send_json({"type": "ask", "question": question, **fields})
            assert receive_until_end(websocket)[-1]["type"] == "done"

    send("one", chat="a")
    send("two", chat="a")
    send("other", chat="b")
    send("none")
    send("three", chat="a")
    assert questions_seen(backend) == [
        ["one"],
        ["one", "two"],
        ["other"],
        ["none"],
        ["one", "two", "three"],
    ]


def reader(request):
    """The part of the instructions that says who the answer is for."""
    return request.system_prompt.partition("# The reader")[2]


def test_the_mode_is_beginner_until_another_one_is_chosen(client, backend):
    settings = {"mode": "beginner", "connection": "automatic", "problem": None}
    assert client.get("/settings", headers=AUTH).json() == settings
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "hi")
        receive_until_end(websocket)
    response = client.patch("/settings", headers=AUTH, json={"mode": "expert"})
    assert response.json() == {**settings, "mode": "expert"}
    # A new server, as after a restart.
    with TestClient(server.create_app(backend, TOKEN)) as restarted:
        assert restarted.get("/settings", headers=AUTH).json()["mode"] == "expert"
        with restarted.websocket_connect(CHAT) as websocket:
            ask(websocket, "hi")
            receive_until_end(websocket)
    beginner, expert = backend.requests
    assert "may be new to Linux" in reader(beginner)
    assert "knows Linux well" in reader(expert)


def test_the_mode_of_the_question_comes_first(client, backend):
    client.patch("/settings", headers=AUTH, json={"mode": "expert"})
    with client.websocket_connect(CHAT) as websocket:
        for mode in ("beginner", "expert"):
            websocket.send_json({"type": "ask", "question": "hi", "mode": mode})
            receive_until_end(websocket)
    assert "may be new to Linux" in reader(backend.requests[0])
    assert "knows Linux well" in reader(backend.requests[1])


@pytest.mark.parametrize("mode", ["root", "", "Expert", 1, True, ["expert"], {}])
def test_an_unknown_mode_is_refused(client, backend, mode):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "ask", "question": "hi", "mode": mode})
        assert websocket.receive_json()["type"] == "rejected"
    assert backend.questions == []
    assert client.patch("/settings", headers=AUTH, json={"mode": mode}).status_code == 422
    assert client.get("/settings", headers=AUTH).json()["mode"] == "beginner"


def test_offline_only_is_kept_until_it_is_changed(client, backend):
    for change in ({"connection": "offline_only"}, {"mode": "expert"}):
        response = client.patch("/settings", headers=AUTH, json=change)
        assert response.json()["connection"] == "offline_only"
    with TestClient(server.create_app(backend, TOKEN)) as restarted:
        settings = {"mode": "expert", "connection": "offline_only", "problem": None}
        assert restarted.get("/settings", headers=AUTH).json() == settings
        response = restarted.patch("/settings", headers=AUTH, json={"connection": "automatic"})
        assert response.json() == {**settings, "connection": "automatic"}


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"mode": "expert", "permission": "always"},
        {"mode": "expert", "connection": "online"},
        {"mode": "expert", "connection": None},
        {"mode": "expert", "connection": True},
    ],
)
def test_unknown_settings_are_refused(client, change):
    assert client.patch("/settings", headers=AUTH, json=change).status_code == 422
    assert client.get("/settings", headers=AUTH).json()["mode"] == "beginner"


def test_settings_need_the_token(client):
    assert client.get("/settings").status_code == 401
    assert client.patch("/settings", json={"mode": "expert"}).status_code == 401
    page = {**AUTH, "Origin": "https://example.com"}
    assert client.patch("/settings", headers=page, json={"mode": "expert"}).status_code == 403
    assert client.get("/settings", headers=AUTH).json()["mode"] == "beginner"


def test_offline_only_has_to_wait_for_an_online_answer(client, backend):
    backend.answering_online = True
    change = {"mode": "expert", "connection": "offline_only"}
    response = client.patch("/settings", headers=AUTH, json=change)
    assert (response.status_code, response.json()) == (409, {"error": server.STILL_ONLINE})
    assert client.get("/settings", headers=AUTH).json()["mode"] == "beginner"
    change["connection"] = "automatic"
    assert client.patch("/settings", headers=AUTH, json=change).status_code == 200


def test_a_damaged_memory_does_not_stop_answers(client, backend, memory_folder):
    memory_folder.mkdir(parents=True, exist_ok=True)
    (memory_folder / "memory.db").write_text("not a database " * 100)
    settings = client.get("/settings", headers=AUTH).json()
    # Nobody knows what was chosen, so nothing goes online.
    assert settings == {
        "mode": "beginner",
        "connection": "offline_only",
        "problem": server.SETTINGS_PROBLEM,
    }
    response = client.patch("/settings", headers=AUTH, json={"mode": "expert"})
    assert response.status_code == 503
    assert response.json() == {"error": server.SETTINGS_PROBLEM}
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "hi")
        assert receive_until_end(websocket)[-1]["type"] == "done"
    assert "may be new to Linux" in reader(backend.requests[0])


def test_settings_never_send_the_text_of_an_error(client, monkeypatch, caplog):
    def fail(*args):
        raise ToolFailed("internal detail at /home/someone")

    monkeypatch.setattr(memory_store, "load_preferences", fail)
    monkeypatch.setattr(memory_store, "save_preference", fail)
    answers = [
        client.get("/settings", headers=AUTH),
        client.patch("/settings", headers=AUTH, json={"mode": "expert"}),
    ]
    assert [answer.status_code for answer in answers] == [200, 503]
    for answer in answers:
        assert "can't be used" in answer.text
        assert "detail" not in answer.text and "/home" not in answer.text
    # But whoever looks for the cause finds it.
    assert caplog.text.count("internal detail") == 2


def test_a_connection_without_a_chat_id_is_one_chat(client, backend):
    with client.websocket_connect(CHAT) as websocket:
        for question in ("one", "two"):
            ask(websocket, question)
            receive_until_end(websocket)
    assert questions_seen(backend) == [["one"], ["one", "two"]]


def test_bad_chat_ids_are_rejected(client, backend):
    with client.websocket_connect(CHAT) as websocket:
        for chat in ("", "a b", "x" * 65, 5, ["a"]):
            websocket.send_json({"type": "ask", "question": "hi", "chat": chat})
            assert websocket.receive_json()["type"] == "rejected"
    assert backend.questions == []


def test_only_the_last_chats_are_kept():
    conversations = server.Conversations()
    first = conversations.get("first")
    for number in range(server.MAX_CHATS - 1):
        conversations.get(str(number))
    assert conversations.get("first") is first
    conversations.get("one more")
    assert len(conversations.chats) == server.MAX_CHATS
    assert "0" not in conversations.chats
    assert conversations.get("first") is first
