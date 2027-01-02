"""Saving chats, opening them again and deleting them, through the server."""

import json
import sqlite3
import threading
from contextlib import closing
from typing import get_args, get_type_hints

import pytest
from fastapi.testclient import TestClient
from test_plans import ALIAS, FOLDER, SECRET, step, system  # noqa: F401
from test_server_approvals import CHAT, TOKEN, WAIT, ask, decide
from test_server_plans import Planning, plan_of, read

from tuxly_brain import chat_events, chat_store, server
from tuxly_brain.backends import (
    Backend,
    BackendError,
    Done,
    Notice,
    TextChunk,
    ToolEnded,
    ToolStarted,
)
from tuxly_brain.backends.base import NOTICE_OPEN
from tuxly_brain.chat_history import recall
from tuxly_brain.tools import PlanStep, disk_health
from tuxly_brain.tools.root_helper import Reply

AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Scripted(Backend):
    """Does what the question says, and calls no model."""

    def __init__(self):
        self.prompts = []

    async def _events(self, request):
        self.prompts.append(request.prompt)
        question = request.prompt.rsplit("\n", 1)[-1]
        yield ToolStarted("1", "disk_usage", "checking disk usage")
        yield ToolEnded("1", "disk_usage", "checked disk usage", duration_ms=5, is_error=False)
        yield TextChunk("Half an ")
        yield TextChunk("answer")
        if question == "fail":
            raise BackendError("No internet.", "offline")
        if question == "wait":
            await request.run_tool("create_folder", {"path": "~/new", "reason": "x"})
        yield Done(f"Answer to {question}")


@pytest.fixture
def backend(home):
    return Scripted()


def window(backend):
    """A window with its own brain. All of them share the saved chats."""
    return TestClient(server.create_app(backend, TOKEN), headers=AUTH)


@pytest.fixture
def client(backend):
    with window(backend) as client:
        yield client


def answer(client, question, chat="a", saved=False):
    """`saved`: the window shows the chat as a saved one."""
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "ask", "question": question, "chat": chat, "saved": saved})
        return read(websocket, "done", "error", "rejected")


def chats(client):
    response = client.get("/chats")
    assert response.status_code == 200
    return response.json()["chats"]


def turns(client, chat="a"):
    response = client.get(f"/chats/{chat}")
    assert response.status_code == 200
    return response.json()["turns"]


def types(turn):
    return [event["type"] for event in turn["events"]]


def history(prompt):
    return [json.loads(line) for line in prompt.splitlines() if line.startswith('{"person"')]


def stored(memory_folder):
    return b"".join(path.read_bytes() for path in memory_folder.iterdir() if path.is_file())


def test_a_chat_is_there_after_a_restart(client, backend):
    sent = answer(client, "one")
    assert sent[0] == {"type": "saved"}
    answer(client, "fail")
    answer(client, "other", "b")
    with window(Scripted()) as restarted:
        assert [(chat["id"], chat["title"]) for chat in chats(restarted)] == [
            ("b", "other"),
            ("a", "one"),
        ]
        first, second = turns(restarted)
    assert first["question"] == "one"
    # The window gets what it was sent, apart from text that the final answer has as well.
    assert first["events"] == [event for event in sent[1:] if event["type"] != "text"]
    assert second["events"][-2:] == [
        {"type": "text", "text": "Half an answer"},
        {"type": "error", "message": "No internet.", "kind": "offline"},
    ]


def test_the_model_knows_what_was_said_before_a_restart(client):
    answer(client, "one")
    answer(client, "fail")
    backend = Scripted()
    with window(backend) as restarted:
        answer(restarted, "two")
        answer(restarted, "three")
    [one, failed] = history(backend.prompts[0])
    assert (one["person"], one["you"]) == ("one", "Answer to one")
    assert one["tools"][0]["tool"] == "disk_usage"
    assert one["tools"][0]["result"].startswith("checked disk usage. What it returned was not")
    assert failed["person"] == "fail" and "no full answer" in failed["you"]
    assert [turn["person"] for turn in history(backend.prompts[1])] == ["one", "fail", "two"]


def test_a_note_from_tuxly_is_not_remembered_as_the_models_words(client):
    """Also not if another backend goes on with the chat, which can't recognise the note."""
    offline = Scripted()
    offline.remembered = lambda text: text.removesuffix(" to one")
    with window(offline) as first:
        shown = answer(first, "one")[-1]["answer"]
        assert turns(first)[0]["events"][-1]["answer"] == shown == "Answer to one"
    online = Scripted()
    with window(online) as restarted:
        answer(restarted, "two")
    assert history(online.prompts[0])[0]["you"] == "Answer"


def test_a_chat_that_is_open_in_two_windows(client, backend):
    answer(client, "one")
    other = Scripted()
    with window(other) as second:
        answer(second, "two")
        answer(client, "three")
        answer(second, "four")
        assert [turn["question"] for turn in turns(second)] == ["one", "two", "three", "four"]
    assert [turn["person"] for turn in history(backend.prompts[-1])] == ["one", "two"]
    assert [turn["person"] for turn in history(other.prompts[-1])] == ["one", "two", "three"]


def test_a_question_without_a_chat_is_not_saved(client, memory_folder):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "ask", "question": "one"})
        assert read(websocket, "done")[0]["type"] == "tool_start"
    assert chats(client) == []


def test_secrets_are_hidden_before_they_are_saved(client, backend, memory_folder, monkeypatch):
    async def events(request):
        # In two pieces, so that neither looks like a secret.
        yield TextChunk("the passw")
        yield TextChunk(f"ord={SECRET} is")
        yield ToolStarted("1", "disk_usage", f"token={SECRET}")
        raise BackendError(f"password={SECRET}")

    monkeypatch.setattr(backend, "_events", events)
    answer(client, f"my password={SECRET}")
    [turn] = turns(client)
    assert turn["question"] == chats(client)[0]["title"] == "my password=[hidden]"
    assert turn["events"][0]["text"] == "the password=[hidden] is"
    assert SECRET.encode() not in stored(memory_folder)


def test_the_title_is_one_short_line(client):
    answer(client, "why\n\nis  it " + "so " * 100 + "slow?")
    [chat] = chats(client)
    assert chat["title"].startswith("why is it so so")
    assert chat["title"].endswith("so…")
    assert len(chat["title"]) <= 80


def test_half_a_character_does_not_stop_the_answer(client):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_text('{"type": "ask", "question": "a\\ud800b", "chat": "a"}')
        assert websocket.receive_json() == {"type": "saved"}
    assert turns(client)[0]["question"] == "a?b"


# Approvals and plans


@pytest.fixture
def planning(system, home):  # noqa: F811
    backend = Planning()
    with window(backend) as client:
        yield client, backend


def test_a_card_is_saved_with_its_outcome(planning, home):
    client, backend = planning
    backend.calls = [("create_folder", {"path": "~/a", "reason": f"token={SECRET}"})]
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "make it")
        [request] = read(websocket, "approval")
        # Saved before the decision, so that it is known if Tuxly ends now.
        assert types(turns(client)[0]) == ["approval"]
        decide(websocket, request)
        rest = read(websocket, "done")
    assert (home / "a").is_dir()
    [turn] = turns(client)
    assert types(turn) == ["approval", "approval_end", "approval_result", "done"]
    assert turn["events"][1:] == rest
    saved = turn["events"][0]
    assert saved["command"] == request["command"]
    assert saved["reason"] == "token=[hidden]"

    # Nothing that is saved can be approved.
    backend.calls = []
    with client.websocket_connect(CHAT) as websocket:
        decide(websocket, saved)
        assert websocket.receive_json()["type"] == "rejected"


@pytest.mark.parametrize("approved", [True, False])
def test_the_model_knows_what_was_decided_before_a_restart(planning, home, approved):
    client, backend = planning
    backend.calls = [("create_folder", {"path": "~/a", "reason": "x"})]
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "make it")
        decide(websocket, read(websocket, "approval")[-1], approved)
        read(websocket, "done")
    later = Scripted()
    with window(later) as restarted:
        answer(restarted, "and now?")
    [turn] = history(later.prompts[0])
    [card] = turn["tools"]
    assert "mkdir" in card["arguments"]
    expected = "Approved and made. Created ~/a." if approved else "The person said no."
    assert card["result"].startswith(expected)


@pytest.fixture
def reading(planning, monkeypatch):
    """A question about the health of a disk, which has no real disk behind it."""
    client, backend = planning
    backend.calls = [("disk_health", {"disk": "sda", "reason": "x"})]
    monkeypatch.setattr(disk_health, "is_there", lambda program: True)
    monkeypatch.setattr(disk_health, "check_helper", lambda action: None)
    monkeypatch.setattr(disk_health, "_disks", lambda: {"sda": {}})
    message = json.dumps({"exit_status": 8, "report": {}})
    monkeypatch.setattr(disk_health, "ask_helper", lambda *_, **__: Reply(message))
    return client


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        (["denied"], "The person said no. Nothing was read."),
        (["expired"], "The person didn't answer in time. Nothing was read."),
        (["stopped"], "Stopped before the person decided. Nothing was read."),
        (["approved", "done"], "Approved and read. sda"),
        (["approved", "failed"], "Approved, but it failed. sda"),
        (["approved", "unknown"], "It is not known whether it was read. sda"),
        # Cut off, before or after the decision.
        (["approved"], "It is not known whether it was read."),
        ([], "It is not known whether it was read."),
    ],
)
def test_a_saved_reading_is_never_called_a_change(reading, saved, expected):
    with reading.websocket_connect(CHAT) as websocket:
        ask(websocket, "is it failing?")
        decide(websocket, read(websocket, "approval")[-1])
        read(websocket, "done")
    [turn] = turns(reading)
    [card, *_] = turn["events"]
    assert card["only_reads"] is True

    ends = [{"type": "approval_end", "id": card["id"], "outcome": name} for name in saved[:1]]
    ends += [
        {"type": "approval_result", "id": card["id"], "outcome": name, "text": "sda"}
        for name in saved[1:]
    ]
    recalled = recall(chat_store.SavedTurn(turn["id"], turn["question"], [card, *ends]))
    text = str(recalled.tools)
    assert expected in text and "a reading" in text
    assert "change" not in text.replace(card["command"], "")


def test_a_plan_is_saved_without_its_arguments(planning, home, memory_folder):
    client, backend = planning
    (home / ".bashrc").write_text("old\n")
    edit = step("edit_config_file", path="~/.bashrc", old_text="old", new_text="new line")
    backend.calls = [plan_of(FOLDER, edit)]
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "set it up")
        decide(websocket, read(websocket, "approval")[-1])
        decide(websocket, read(websocket, "approval")[-1])
        decide(websocket, read(websocket, "approval")[-1], approved=False)
        read(websocket, "done")
    [turn] = turns(client)
    plan = turn["events"][0]
    assert plan["kind"] == "plan"
    assert "+new line" in plan["steps"][1]["details"]
    content = stored(memory_folder)
    assert b"arguments" not in content and b"new_text" not in content
    steps = [
        (event["number"], event["status"])
        for event in turn["events"]
        if event["type"] == "plan_step"
    ]
    assert steps == [(1, "running"), (1, "done"), (2, "running"), (2, "declined")]

    later = Scripted()
    with window(later) as restarted:
        answer(restarted, "and now?")
    [card, *_] = history(later.prompts[0])[0]["tools"]
    assert card["result"].startswith("Approved. How far it got:")
    assert "1. create the folder ~/dev: done. the folder ~/dev is there" in card["result"]
    assert "~/.bashrc: declined." in card["result"]


def test_stopping_is_saved(client, home):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "wait")
        read(websocket, "approval")
        websocket.send_json({"type": "stop"})
        read(websocket, "stopped")
    [turn] = turns(client)
    assert types(turn)[-3:] == ["approval", "approval_end", "stopped"]
    assert turn["events"][-2]["outcome"] == "stopped"


def test_a_stop_while_the_end_is_saved(client, monkeypatch):
    saving, go_on = threading.Event(), threading.Event()
    add_event = chat_store.ChatStore.add_event

    def slow(store, turn, event):
        if event["type"] == "done":
            saving.set()
            assert go_on.wait(WAIT)
        add_event(store, turn, event)

    monkeypatch.setattr(chat_store.ChatStore, "add_event", slow)
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "one")
        assert saving.wait(WAIT)
        websocket.send_json({"type": "stop"})
        threading.Timer(0.1, go_on.set).start()
        assert read(websocket, "stopped", "done")[-1]["type"] == "stopped"
        # Nothing else comes for the first question.
        ask(websocket, "two")
        read(websocket, "done")


def test_a_lost_connection_ends_the_saved_answer(client, home):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "wait")
        read(websocket, "approval")
    [turn] = turns(client)
    assert types(turn)[-2:] == ["approval", "stopped"]
    later = Scripted()
    with window(later) as restarted:
        answer(restarted, "and?")
    assert "Nothing was changed" in history(later.prompts[0])[0]["tools"][-1]["result"]


def test_a_turn_that_was_cut_off_claims_nothing(client, home):
    """Like after a crash, when the end was never saved."""
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "wait")
        read(websocket, "approval")
        # Also waits until everything so far is saved.
        assert types(turns(client)[0])[-1] == "approval"
        with closing(sqlite3.connect(chat_store.ChatStore().path)) as database, database:
            database.execute("CREATE TRIGGER full BEFORE INSERT ON events BEGIN "
                             "SELECT RAISE(ABORT, 'disk full'); END")  # fmt: skip
        websocket.send_json({"type": "stop"})
        [problem, _, _] = read(websocket, "stopped")
        assert problem["type"] == "not_saved" and "disk full" in problem["message"]
    assert types(turns(client)[0])[-1] == "approval"
    later = Scripted()
    with window(later) as restarted:
        answer(restarted, "and?")
    assert "not known" in history(later.prompts[0])[0]["tools"][-1]["result"]


# Deleting


def test_a_deleted_chat_is_gone(client, backend, memory_folder):
    answer(client, "a very special question")
    answer(client, "keep this", "b")
    assert client.delete("/chats/a").json() == {"problem": None}
    assert [chat["id"] for chat in chats(client)] == ["b"]
    assert client.get("/chats/a").status_code == 404
    assert b"special" not in stored(memory_folder)
    # Twice, like from two windows.
    assert client.delete("/chats/a").status_code == 200
    # A window that still shows it can't bring it back.
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "ask", "question": "more", "chat": "a"})
        message = websocket.receive_json()
        assert message["type"] == "rejected" and "deleted" in message["message"]
    assert "more" not in str(backend.prompts)


def test_a_chat_that_was_deleted_in_another_window(client, backend):
    answer(client, "one")
    with window(Scripted()) as second:
        second.delete("/chats/a")
    [error] = answer(client, "two")
    assert error["type"] == "error" and "deleted" in error["message"]
    assert len(backend.prompts) == 1
    assert chats(client) == []


@pytest.mark.parametrize("reopened", [True, False])
def test_a_chat_that_was_deleted_after_it_was_only_opened(client, reopened):
    """This brain never answered in it: it was just opened, or Tuxly was started again."""
    answer(client, "one")
    backend = Scripted()
    with window(backend) as second:
        if reopened:
            assert len(turns(second)) == 1
        client.delete("/chats/a")
        for _ in range(2):
            [error] = answer(second, "two", saved=True)
            assert error["type"] == "error" and "deleted" in error["message"]
        assert chats(second) == []
    assert backend.prompts == []


def test_a_chat_that_dropped_out_of_the_last_ones(client, backend):
    answer(client, "one")
    for number in range(server.MAX_CHATS):
        answer(client, "x", f"other-{number}")
    with window(Scripted()) as second:
        second.delete("/chats/a")
    [error] = answer(client, "two", saved=True)
    assert "deleted" in error["message"]
    assert "a" not in [chat["id"] for chat in chats(client)]


@pytest.mark.parametrize("saved", [1, "true", None, []])
def test_saved_must_be_true_or_false(client, saved):
    message = {"type": "ask", "question": "x", "chat": "a", "saved": saved}
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json(message)
        assert websocket.receive_json()["type"] == "rejected"


@pytest.mark.parametrize("same_window", [True, False])
def test_deleting_a_chat_while_it_is_answering(client, home, memory_folder, same_window):
    with client.websocket_connect(CHAT) as websocket, window(Scripted()) as second:
        ask(websocket, "wait")
        request = read(websocket, "approval")[-1]
        (client if same_window else second).delete("/chats/a")
        # The answer goes on, but nothing of it is saved.
        decide(websocket, request)
        messages = read(websocket, "done")
        assert "deleted" in next(m for m in messages if m["type"] == "not_saved")["message"]
    assert (home / "new").is_dir()
    assert chats(client) == []
    assert b"wait" not in stored(memory_folder)


# Problems with the file


def limit_size(monkeypatch):
    """A real "disk is full" from SQLite."""
    real = sqlite3.connect

    def connect(*args, **kwargs):
        database = real(*args, **kwargs)
        pages = database.execute("PRAGMA page_count").fetchone()[0]
        database.execute(f"PRAGMA max_page_count = {max(pages, 1)}")
        return database

    monkeypatch.setattr(chat_store.sqlite3, "connect", connect)


def test_tuxly_answers_when_the_disk_is_full(client, backend, monkeypatch, memory_folder):
    answer(client, "one")
    with monkeypatch.context() as patch:
        limit_size(patch)
        messages = answer(client, "x" * 9000)
        assert messages[0]["type"] == "not_saved"
        assert "full" in messages[0]["message"]
        assert [message["type"] for message in messages].count("not_saved") == 1
        assert messages[-1]["type"] == "done"
        # The chat still has what fitted, and the model still knows everything.
        assert [turn["question"] for turn in turns(client)] == ["one"]
    answer(client, "three")
    assert [turn["person"][:3] for turn in history(backend.prompts[-1])] == ["one", "xxx"]
    assert [turn["question"] for turn in turns(client)] == ["one", "three"]


def test_a_disk_that_gets_full_halfway(client, backend, monkeypatch):
    async def events(request):
        limit_size(monkeypatch)
        yield TextChunk("x" * 90_000)
        yield ToolStarted("1", "disk_usage", "checking disk usage")
        yield Done("Answer")

    monkeypatch.setattr(backend, "_events", events)
    messages = answer(client, "one")
    assert [message["type"] for message in messages[-2:]] == ["not_saved", "done"]
    # Nothing after the gap, so that it can't be mistaken for the whole answer.
    assert turns(client)[0]["events"] == []


@pytest.mark.parametrize("newer", [True, False])
def test_tuxly_answers_when_the_file_can_not_be_used(client, memory_folder, newer):
    answer(client, "one")
    path = memory_folder / "chats.db"
    if newer:
        with closing(sqlite3.connect(path)) as database:
            database.execute("PRAGMA user_version = 99")
    else:
        path.write_bytes(b"damaged" * 1000)
    before = path.read_bytes()
    messages = answer(client, "two")
    assert messages[0]["type"] == "not_saved" and "chats.db" in messages[0]["message"]
    assert messages[-1] == {"type": "done", "answer": "Answer to two"}
    for response in (client.get("/chats"), client.get("/chats/a"), client.delete("/chats/a")):
        assert response.status_code == 503
        assert "chats.db" in response.json()["error"]
    assert path.read_bytes() == before


def test_no_resultwithout_what_the_window_shows(client, monkeypatch):
    """The file is locked for a moment, just when a reopened chat goes on."""
    answer(client, "one")
    monkeypatch.setattr(chat_store, "BUSY_TIMEOUT_S", 0.05)
    backend = Scripted()
    with window(backend) as restarted:
        with closing(sqlite3.connect(chat_store.ChatStore().path)) as other:
            other.execute("BEGIN EXCLUSIVE")
            [error] = answer(restarted, "two", saved=True)
            assert error["type"] == "error"
            assert "can't read what was said before" in error["message"]
            assert "locked" in error["message"]
            # A new chat has nothing that could be missing.
            assert answer(restarted, "new", "b")[-1]["type"] == "done"
        assert answer(restarted, "two", saved=True)[-1]["type"] == "done"
        answer(restarted, "three", saved=True)
    assert [turn["person"] for turn in history(backend.prompts[-1])] == ["one", "two"]


APPROVAL = {"type": "approval", "id": "r", "timeout_s": 600, "kind": "change",
            "command": "mkdir x", "explanation": "", "risk": "low", "needs_root": False,
            "reason": "", "details": ""}  # fmt: skip


@pytest.mark.parametrize(
    "bad",
    [
        "{}",
        "[]",
        "not json",
        "[" * 100_000,
        '{"type": "done"}',
        '{"type": "done", "answer": 5}',
        '{"type": "new"}',
        '{"type": ["done"]}',
        '{"type": "approval_end", "id": "r", "outcome": "maybe"}',
        '{"type": "approval_end", "id": "r", "outcome": []}',
        '{"type": "approval", "id": "r", "timeout_s": 1, "kind": "plan", "goal": "", "steps": [1]}',
        json.dumps({**APPROVAL, "step": {}}),
        json.dumps({**APPROVAL, "kind": []}),
        # The window would try to show it as text.
        json.dumps({**APPROVAL, "not_logged": {}}),
        '{"type": "approval_result", "id": "r", "outcome": "done", "text": "", "not_logged": [1]}',
        # Would make the card say that nothing was changed.
        json.dumps({**APPROVAL, "only_reads": "no"}),
    ],
)
def test_an_event_that_can_not_be_read_cuts_the_turn_off(client, bad):
    answer(client, "one")
    store = chat_store.ChatStore()
    [turn] = turns(client)
    with closing(sqlite3.connect(store.path)) as database, database:
        database.execute("DELETE FROM events")
        for event in (json.dumps(APPROVAL), bad, '{"type": "stopped"}'):
            database.execute("INSERT INTO events (turn, event) VALUES (?, ?)", (turn["id"], event))
    assert turns(client)[0]["events"] == [APPROVAL]
    backend = Scripted()
    with window(backend) as restarted:
        assert answer(restarted, "two", saved=True)[-1]["type"] == "done"
    [card] = history(backend.prompts[0])[0]["tools"]
    # The decision may be what can't be read.
    assert card["result"] == "It is not known whether it was made."


def test_every_value_that_is_sent_can_be_read_again():
    events = chat_events.EVENTS
    assert events["approval_end"]["outcome"] == set(get_args(server.Outcome))
    assert events["plan_step"]["status"] == set(get_args(get_type_hints(PlanStep)["status"]))
    assert events["error"]["kind"] >= {"offline", "other"}


# Together with a notice that has to be confirmed first


def test_a_question_refused_because_of_the_notice_is_not_saved(client, backend):
    answer(client, "one")
    before = turns(client)
    backend.notice = Notice("It costs money", ())
    # In a new chat, in one that is saved, and in one that was opened again.
    for chat, saved in (("new", False), ("a", False), ("a", True)):
        assert answer(client, "two", chat, saved) == [{"type": "rejected", "message": NOTICE_OPEN}]
    assert [chat["id"] for chat in chats(client)] == ["a"]
    assert turns(client) == before
    assert len(backend.prompts) == 1

    # Afterwards the chat goes on, and the model hears nothing of the refused questions.
    client.post(f"/notice/{backend.notice.id}")
    assert answer(client, "three", saved=True)[-1]["type"] == "done"
    assert [turn["question"] for turn in turns(client)] == ["one", "three"]
    assert "one" in backend.prompts[-1]
    assert "two" not in backend.prompts[-1]


def test_a_saved_chat_can_be_read_before_the_notice_is_confirmed(client, home):
    answer(client, "one")
    restarted = Scripted()
    restarted.notice = Notice("It costs money", ())
    with window(restarted) as other:
        assert turns(other) == turns(client)
        assert answer(other, "two", saved=True)[-1]["type"] == "rejected"
        other.post(f"/notice/{restarted.notice.id}")
        assert answer(other, "two", saved=True)[-1]["type"] == "done"
    assert "Answer to one" in restarted.prompts[0]


def test_clearing_the_history(client, backend, monkeypatch, caplog):
    for chat in "abc":
        answer(client, "one", chat)
    result = client.delete("/chats").json()
    assert sorted(result["deleted"]) == ["a", "b", "c"] and result["problem"] is None
    assert chats(client) == []
    # A window that still shows one can't bring it back, but a new chat works.
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "ask", "question": "more", "chat": "a"})
        assert websocket.receive_json()["type"] == "rejected"
    answer(client, "new", "d")
    assert [chat["id"] for chat in chats(client)] == ["d"]

    # The details of a problem are only in the log.
    monkeypatch.setattr(chat_store.ChatStore, "_clean_up", lambda *args: "the details")
    assert client.delete("/chats").json() == {"deleted": ["d"], "problem": server.CHATS_LEFT}
    assert "the details" in caplog.text


# Protection


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/chats"), ("DELETE", "/chats"), ("GET", "/chats/a"), ("DELETE", "/chats/a")],
)
def test_chats_need_the_token_and_a_known_origin(client, method, path):
    answer(client, "one")
    client.headers.pop("Authorization")
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert client.request(method, path, headers=headers).status_code == 401
        assert client.request(method, f"{path}?token={TOKEN}", headers=headers).status_code == 401
    headers = {**AUTH, "Origin": "https://example.com"}
    assert client.request(method, path, headers=headers).status_code == 403
    client.headers.update(AUTH)
    assert len(chats(client)) == 1


def test_only_the_window_may_delete_from_a_page(client):
    preflight = {
        "Access-Control-Request-Method": "DELETE",
        "Access-Control-Request-Headers": "authorization",
    }
    for origin, status in (("tauri://localhost", 200), ("https://example.com", 400)):
        headers = {**preflight, "Origin": origin}
        assert client.options("/chats/a", headers=headers).status_code == status
