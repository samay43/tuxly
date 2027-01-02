"""Asking the window before a change, from the tool to the WebSocket and back."""

import asyncio
import threading
import time
from dataclasses import dataclass, replace

import pytest
from fastapi.testclient import TestClient

from tuxly_brain import server
from tuxly_brain.backends import (
    Backend,
    BackendError,
    Done,
    ToolEnded,
    ToolStarted,
    event_to_dict,
)
from tuxly_brain.tools import (
    TOOLS,
    Change,
    ChangeEnded,
    ChangeTool,
    ToolFailed,
    ToolRefused,
    ToolResult,
    calling,
    folders,
)

TOKEN = "test-token"
CHAT = f"/chat?token={TOKEN}"
WAIT = 5


class Disk:
    """A change tool that only writes to a temporary folder, and can be held up halfway."""

    def __init__(self, folder):
        self.folder = folder
        self.error = None
        self.started = threading.Event()
        self.go_on = threading.Event()
        self.go_on.set()
        self.only_reads = False

    def files(self):
        return sorted(path.name for path in self.folder.iterdir())

    def plan(self, name):
        def make():
            self.started.set()
            assert self.go_on.wait(WAIT)
            if self.error:
                raise self.error
            (self.folder / name).touch()
            return f"Created {name}. password=hunter2"

        return Change(
            command=f"touch {name}",
            explanation=f"Creates {name}.",
            risk="medium",
            needs_root=True,
            make=make,
            reason="You asked for it.",
            details="+ one\n+ two",
            only_reads=self.only_reads,
        )


@pytest.fixture
def disk(tmp_path, monkeypatch):
    folder = tmp_path / "disk"
    folder.mkdir()
    disk = Disk(folder)
    tool = ChangeTool(
        name="touch",
        description="",
        progress="preparing a file",
        finished="created a file",
        input_schema={"properties": {"name": {"type": "string"}}, "required": ["name"]},
        plan=disk.plan,
    )
    monkeypatch.setitem(TOOLS, "touch", tool)
    return disk


class ChangingBackend(Backend):
    """Creates every file named in the question, all at once, and then answers."""

    def __init__(self):
        self.results = []
        # Set by a test once it has the request, because how long that takes is not known.
        self.shown = threading.Event()

    async def _until_shown(self):
        assert await asyncio.to_thread(self.shown.wait, WAIT)

    async def _events(self, request):
        question = request.prompt.rsplit("\n", 1)[-1]
        if question == "read":
            result = await request.run_tool("list_folder", {"path": "~"})
            yield Done(result.text)
            return
        if question == "fail while asking":
            task = asyncio.create_task(request.run_tool("touch", {"name": "a"}))
            await self._until_shown()
            try:
                raise BackendError("The model is gone.")
            finally:
                task.cancel()
        if question == "give up one":
            task = asyncio.create_task(request.run_tool("touch", {"name": "a"}))
            await self._until_shown()
            task.cancel()
            await asyncio.wait([task])
            question = "b"
        if question == "late":
            # Like a tool call that the model's software notices too late that it should stop.
            try:
                await asyncio.Event().wait()
            finally:
                self.late = asyncio.create_task(self._late(request))
        if question == "end without a word":
            self.late = asyncio.create_task(request.run_tool("touch", {"name": "a"}))
            await self._until_shown()
            return
        if question == "slow to close":
            tool = asyncio.create_task(request.run_tool("touch", {"name": "a"}))
            try:
                await asyncio.Event().wait()
            finally:
                # The real SDK also waits for its tools. This one can't be cancelled.
                self.results.append(await tool)
        names = question.split()
        for name in names:
            yield ToolStarted(name, "touch", "preparing a file")
        # In their own tasks, like the real SDK runs them.
        tasks = [
            asyncio.create_task(request.run_tool("touch", {"name": name}), name=name)
            for name in names
        ]
        try:
            results = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
        self.results += results
        for name, result in zip(names, results, strict=True):
            yield ToolEnded(name, "touch", "created a file", 1, result.is_error)
        yield Done("Finished.")

    async def _late(self, request):
        await asyncio.sleep(0.05)
        self.results.append(await request.run_tool("touch", {"name": "late"}))


@pytest.fixture
def backend():
    return ChangingBackend()


@pytest.fixture
def client(backend, disk):
    with TestClient(server.create_app(backend, TOKEN)) as client:
        yield client


def ask(websocket, question):
    websocket.send_json({"type": "ask", "question": question, "chat": "a"})
    assert websocket.receive_json() == {"type": "saved"}


def receive(websocket, *types):
    """The next message of one of these types. Progress in between is skipped."""
    while True:
        event = websocket.receive_json()
        if event["type"] in types:
            return event
        assert event["type"] in ("tool_start", "tool_end"), event


def decide(websocket, request, approved=True):
    websocket.send_json({"type": "decision", "id": request["id"], "approved": approved})


def outcome(websocket):
    return receive(websocket, "approval_end")["outcome"]


def test_the_shown_change_is_made_after_yes(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        assert len(request.pop("id")) >= 20
        assert request == {
            "type": "approval",
            "timeout_s": server.APPROVAL_TIMEOUT,
            "kind": "change",
            "command": "touch a",
            "explanation": "Creates a.",
            "risk": "medium",
            "needs_root": True,
            "reason": "You asked for it.",
            "details": "+ one\n+ two",
            "undo": "",
            "only_reads": False,
        }
        assert disk.files() == []


def test_the_window_hears_that_something_is_only_read(client, disk, monkeypatch):
    monkeypatch.setattr(calling, "READING_TOOLS", {"touch"})
    disk.only_reads = True
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        assert receive(websocket, "approval")["only_reads"] is True


def test_the_window_hears_how_the_change_went(client, disk):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        decide(websocket, request)
        assert receive(websocket, "approval_end") == {
            "type": "approval_end",
            "id": request["id"],
            "outcome": "approved",
        }
        assert receive(websocket, "approval_result") == {
            "type": "approval_result",
            "id": request["id"],
            "outcome": "done",
            "text": "Created a. password=[hidden]",
        }
        assert receive(websocket, "done")["answer"] == "Finished."
    assert disk.files() == ["a"]


def test_a_failed_change_is_reported_with_its_reason(client, disk):
    disk.error = ToolFailed("x" * 5000 + " token=hunter2 the end")
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        decide(websocket, receive(websocket, "approval"))
        assert outcome(websocket) == "approved"
        result = receive(websocket, "approval_result")
        assert result["outcome"] == "failed"
        assert result["text"].endswith("the end")
        assert "hunter2" not in result["text"]
        assert len(result["text"]) < 2100
        receive(websocket, "done")


def test_secrets_in_a_refusal_do_not_reach_the_window(client, disk):
    """The tools only hide them in results and failures."""
    disk.error = ToolRefused("password=hunter2 is not allowed")
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        decide(websocket, receive(websocket, "approval"))
        receive(websocket, "approval_end")
        text = receive(websocket, "approval_result")["text"]
        assert "not allowed" in text and "hunter2" not in text
        receive(websocket, "done")


def test_a_real_tool_makes_exactly_what_was_shown(client, home, monkeypatch, backend):
    monkeypatch.setitem(TOOLS, "touch", folders.CREATE)

    async def create(request):
        arguments = {"path": "~/new one", "reason": "You asked for it."}
        await request.run_tool("touch", arguments)
        yield Done("Finished.")

    monkeypatch.setattr(backend, "_events", create)
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        assert request["command"] == f"mkdir -p '{home}/new one'"
        assert list(home.iterdir()) == []
        decide(websocket, request)
        receive(websocket, "done", "approval_end")
        assert receive(websocket, "approval_result")["outcome"] == "done"
        receive(websocket, "done")
    assert list(home.iterdir()) == [home / "new one"]


def test_deny_changes_nothing_and_the_chat_goes_on(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        decide(websocket, receive(websocket, "approval"), approved=False)
        assert outcome(websocket) == "denied"
        # The answer goes on, and nothing claims that a change was made.
        assert receive(websocket, "done", "approval_result")["type"] == "done"
        assert disk.files() == []
        assert "the person said no" in backend.results[0].text
        ask(websocket, "b")
        decide(websocket, receive(websocket, "approval"))
        assert outcome(websocket) == "approved"
        receive(websocket, "approval_result")
        receive(websocket, "done")
    assert disk.files() == ["b"]


@pytest.mark.parametrize("approved", ["true", "yes", 1, None, [True], {}, "missing"])
def test_only_a_real_true_is_a_yes(client, disk, approved):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        message = {"type": "decision", "id": receive(websocket, "approval")["id"]}
        if approved != "missing":
            message["approved"] = approved
        websocket.send_json(message)
        assert outcome(websocket) == "denied"
        receive(websocket, "done")
    assert disk.files() == []


@pytest.mark.parametrize(
    "message",
    [
        {"type": "decision", "approved": True},
        {"type": "decision", "id": None, "approved": True},
        {"type": "decision", "id": ["x"], "approved": True},
        {"type": "decision", "id": "", "approved": True},
        {"type": "decision", "id": "guess", "approved": True},
        {"type": "decision", "id": "é", "approved": True},
        {"type": "approve", "approved": True},
    ],
)
def test_a_reply_to_no_request_approves_nothing(client, disk, message):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        websocket.send_json(message)
        assert receive(websocket, "rejected")
        assert disk.files() == []
        # The answer was not harmed, and the real request is still open.
        decide(websocket, request, approved=False)
        assert outcome(websocket) == "denied"
        receive(websocket, "done")
    assert disk.files() == []


def test_a_decision_before_any_question_is_rejected(client):
    with client.websocket_connect(CHAT) as websocket:
        websocket.send_json({"type": "decision", "id": "x", "approved": True})
        assert websocket.receive_json()["type"] == "rejected"


def test_an_id_works_once(client, disk):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b")
        first = receive(websocket, "approval")
        # An impatient double click, and a change of mind.
        decide(websocket, first, approved=False)
        decide(websocket, first)
        decide(websocket, first)
        seen = [receive(websocket, "approval_end", "rejected", "approval") for _ in range(4)]
        assert sorted(event["type"] for event in seen) == [
            "approval",
            "approval_end",
            "rejected",
            "rejected",
        ]
        [second] = [event for event in seen if event["type"] == "approval"]
        assert second["id"] != first["id"]
        assert disk.files() == []
        decide(websocket, first)
        assert receive(websocket, "rejected", "approval_end")["type"] == "rejected"
        decide(websocket, second, approved=False)
        assert outcome(websocket) == "denied"
        receive(websocket, "done")
        # An answer that is over takes no decisions either.
        decide(websocket, second)
        receive(websocket, "rejected")
    assert disk.files() == []


def test_a_reply_on_another_connection_does_not_count(client, disk):
    with client.websocket_connect(CHAT) as websocket, client.websocket_connect(CHAT) as other:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        decide(other, request)
        receive(other, "rejected")
        # Not even while it has a request of its own.
        ask(other, "b")
        own = receive(other, "approval")
        decide(other, request)
        receive(other, "rejected")
        assert disk.files() == []
        decide(websocket, request, approved=False)
        decide(other, own, approved=False)
        receive(websocket, "done", "approval_end")
        receive(other, "done", "approval_end")
    assert disk.files() == []


def test_no_answer_in_time_is_a_no(disk, backend):
    app = server.create_app(backend, TOKEN, approval_timeout=0.05)
    with TestClient(app) as client, client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        request = receive(websocket, "approval")
        assert request["timeout_s"] == 0.05
        assert outcome(websocket) == "expired"
        receive(websocket, "done")
        decide(websocket, request)
        receive(websocket, "rejected")
    assert disk.files() == []
    assert "didn't answer in time" in backend.results[0].text


def test_the_time_starts_when_a_request_is_shown(disk, backend):
    app = server.create_app(backend, TOKEN, approval_timeout=0.6)
    with TestClient(app) as client, client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b")
        for _ in range(2):
            request = receive(websocket, "approval")
            # Together longer than the limit.
            time.sleep(0.4)
            decide(websocket, request, approved=False)
            assert outcome(websocket) == "denied"
        receive(websocket, "done")


def test_stop_while_asking_changes_nothing(client, disk):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b")
        request = receive(websocket, "approval")
        websocket.send_json({"type": "stop"})
        # The open card is ended, and the one that was waiting for its turn never appears.
        end = receive(websocket, "approval_end", "stopped", "approval")
        assert end == {"type": "approval_end", "id": request["id"], "outcome": "stopped"}
        assert receive(websocket, "stopped", "approval")["type"] == "stopped"
        decide(websocket, request)
        assert receive(websocket, "rejected", "approval")["type"] == "rejected"
        ask(websocket, "c")
        decide(websocket, receive(websocket, "approval"), approved=False)
        assert outcome(websocket) == "denied"
        receive(websocket, "done")
    assert disk.files() == []


def test_a_closed_window_changes_nothing(client, disk):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b")
        receive(websocket, "approval")
    time.sleep(0.1)
    assert disk.files() == []
    assert not disk.started.is_set()


def test_stop_during_the_change_claims_nothing(client, disk):
    """It can't be undone halfway, so neither the window nor the next question hears "done"."""
    disk.go_on.clear()
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a")
        decide(websocket, receive(websocket, "approval"))
        assert outcome(websocket) == "approved"
        assert disk.started.wait(WAIT)
        websocket.send_json({"type": "stop"})
        # No result, so the window knows that it doesn't know.
        assert receive(websocket, "stopped", "approval_result")["type"] == "stopped"
        disk.go_on.set()
        ask(websocket, "read")
        assert receive(websocket, "done", "approval_result")["type"] == "done"


def test_a_change_that_was_waiting_is_remembered_as_not_started(client, disk, backend, monkeypatch):
    """The next question must not hear that it may have been made."""
    disk.go_on.clear()
    prompts = []
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b")
        decide(websocket, receive(websocket, "approval"))
        assert outcome(websocket) == "approved"
        assert disk.started.wait(WAIT)
        websocket.send_json({"type": "stop"})
        receive(websocket, "stopped")
        disk.go_on.set()

        async def remember(request):
            prompts.append(request.prompt)
            yield Done("")

        monkeypatch.setattr(backend, "_events", remember)
        ask(websocket, "c")
        receive(websocket, "done")
    assert "may or may not have finished" in prompts[0]
    assert "Stopped before it was started. Nothing was changed." in prompts[0]


def test_only_one_request_is_open_at_a_time(client, disk):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "a b c")
        shown = []
        for approved in (True, False, True):
            request = receive(websocket, "approval", "approval_result")
            while request["type"] != "approval":
                request = receive(websocket, "approval", "approval_result")
            shown.append(request["command"])
            decide(websocket, request, approved)
            event = receive(websocket, "approval_end", "approval_result")
            while event["type"] != "approval_end":
                event = receive(websocket, "approval_end", "approval_result")
            # The end of a request always comes before the next one.
            assert event["id"] == request["id"]
        while receive(websocket, "done", "approval_result")["type"] != "done":
            pass
    assert disk.files() == [shown[0][-1], shown[2][-1]]


def test_a_tool_from_an_earlier_answer_cannot_ask_in_the_next(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "late")
        websocket.send_json({"type": "stop"})
        receive(websocket, "stopped")
        ask(websocket, "b")
        request = receive(websocket, "approval")
        assert request["command"] == "touch b"
        time.sleep(0.2)
        assert "the person said no" in backend.results[0].text
        decide(websocket, request, approved=False)
        assert outcome(websocket) == "denied"
        assert receive(websocket, "done", "approval")["type"] == "done"
    assert disk.files() == []


def eventually(condition):
    deadline = time.monotonic() + 2
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def test_a_lost_connection_ends_the_question_at_once(client, disk, backend):
    """Not only when the backend has closed, because that can be waiting for this very answer."""
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "slow to close")
        receive(websocket, "approval")
    assert eventually(lambda: backend.results)
    assert backend.results[0].is_error
    assert disk.files() == []


def test_a_backend_that_ends_early_leaves_no_open_question(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "end without a word")
        request = receive(websocket, "approval")
        backend.shown.set()
        assert eventually(lambda: backend.late.done())
        assert backend.late.result().is_error
        decide(websocket, request)
        receive(websocket, "rejected")
    assert disk.files() == []


def test_a_failing_model_closes_the_request(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "fail while asking")
        request = receive(websocket, "approval")
        backend.shown.set()
        end = receive(websocket, "approval_end", "error")
        assert end == {"type": "approval_end", "id": request["id"], "outcome": "stopped"}
        assert receive(websocket, "error")["message"] == "The model is gone."
        decide(websocket, request)
        receive(websocket, "rejected")
    assert disk.files() == []


def test_one_abandoned_request_does_not_block_the_next(client, disk, backend):
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "give up one")
        first = receive(websocket, "approval")
        backend.shown.set()
        assert receive(websocket, "approval_end", "approval")["outcome"] == "stopped"
        second = receive(websocket, "approval")
        decide(websocket, first)
        receive(websocket, "rejected")
        decide(websocket, second)
        assert outcome(websocket) == "approved"
        receive(websocket, "approval_result")
        receive(websocket, "done")
    assert disk.files() == ["b"]


def test_events_say_which_tools_make_changes():
    for name, expected in {"system_packages": True, "services": False, "unknown": False}.items():
        for event in (ToolStarted("1", name, ""), ToolEnded("1", name, "", 1, True)):
            assert event_to_dict(event)["makes_changes"] is expected


def test_reading_never_asks(client, home):
    (home / "notes").mkdir()
    with client.websocket_connect(CHAT) as websocket:
        ask(websocket, "read")
        event = websocket.receive_json()
        assert event["type"] == "done"
        assert "notes" in event["answer"]


# Moments that are too short to hit through a real connection


def change(made):
    return Change("touch a", "Creates a.", "low", False, lambda: made.append(1) or "Done.")


def approvals(timeout=WAIT):
    sent = []

    async def send(message):
        await asyncio.sleep(0)
        sent.append(message)

    return server.Approvals(send, timeout), sent


async def until(condition):
    async with asyncio.timeout(WAIT):
        while not condition():
            await asyncio.sleep(0)


@pytest.mark.parametrize("steps", range(8))
@pytest.mark.parametrize("cancel", [True, False])
def test_yes_and_stop_at_the_same_moment(monkeypatch, steps, cancel):
    """Whatever comes after a stop, nothing new is started. `cancel` is what a backend does late."""

    async def run():
        made = []
        asking, sent = approvals()
        task = asyncio.create_task(asking.approve(change(made)))
        await until(lambda: sent)
        assert asking.decide(server.Decision(sent[0]["id"], True))
        for _ in range(steps):
            await asyncio.sleep(0)
        finished_before = task.done()
        asking.close()
        if cancel:
            task.cancel()
        [answer] = await asyncio.gather(task, return_exceptions=True)
        if not finished_before:
            assert answer is not True
        assert not [message for message in sent if message.get("outcome") == "done"]

    asyncio.run(run())


def test_stop_before_yes_wins():
    async def run():
        asking, sent = approvals()
        task = asyncio.create_task(asking.approve(change([])))
        await until(lambda: sent)
        _, reply = asking.open
        asking.close()
        assert reply.result() is False
        assert not asking.decide(server.Decision(sent[0]["id"], True))
        assert await asyncio.wait_for(task, WAIT) is False
        assert await asking.approve(change([])) is False
        assert len(sent) == 1

    asyncio.run(run())


def test_the_first_reply_counts():
    """Even if the second one arrives before anything could happen with the first."""

    async def run():
        asking, sent = approvals()
        task = asyncio.create_task(asking.approve(change([])))
        await until(lambda: sent)
        assert asking.decide(server.Decision(sent[0]["id"], False))
        assert not asking.decide(server.Decision(sent[0]["id"], True))
        assert await task is False

    asyncio.run(run())


@pytest.mark.parametrize("error", [server.WebSocketDisconnect(1006), RuntimeError("closed")])
@pytest.mark.parametrize("arrives", [0, 1])
def test_a_lost_connection_is_a_no(error, arrives):
    """Also if it is lost between the yes and the message that says it was received."""

    async def run():
        sent = []

        async def send(message):
            if len(sent) == arrives:
                raise error
            sent.append(message)

        asking = server.Approvals(send, WAIT)
        task = asyncio.create_task(asking.approve(change([])))
        if arrives:
            await until(lambda: sent)
            asking.decide(server.Decision(sent[0]["id"], True))
        assert await asyncio.wait_for(task, WAIT) is False

    asyncio.run(run())


def test_a_result_belongs_to_its_own_change():
    """Also if another one looks the same."""

    async def run():
        asking, sent = approvals()
        first = change([])
        changes = [first, replace(first)]
        for one in changes:
            task = asyncio.create_task(asking.approve(one))
            await until(lambda: asking.open and sent and sent[-1]["type"] == "approval")
            asking.decide(server.Decision(sent[-1]["id"], True))
            assert await task
        ids = [message["id"] for message in sent if message["type"] == "approval"]
        await asking.report(ChangeEnded(change([]), ToolResult("Never approved.")))
        await asking.report(ChangeEnded(changes[1], ToolResult("Second.")))
        await asking.report(ChangeEnded(changes[0], ToolResult("First.")))
        results = [(m["id"], m["text"]) for m in sent if m["type"] == "approval_result"]
        assert results == [(ids[1], "Second."), (ids[0], "First.")]

    asyncio.run(run())


def test_what_the_window_cannot_show_is_a_no():
    @dataclass(frozen=True)
    class BiggerChange(Change):
        steps: tuple = ()

    async def run():
        asking, sent = approvals()
        bigger = BiggerChange("a", "b", "low", False, lambda: "", steps=("rm",))
        for unknown in (bigger, object(), None, {"command": "ls"}):
            assert await asking.approve(unknown) is False
        assert sent == []

    asyncio.run(run())


def test_a_change_that_was_given_up_halfway_is_unknown(disk):
    """The answer goes on, but this tool call was cancelled, for example by the model's software."""
    disk.go_on.clear()
    reports = []

    async def run():
        async def yes(change):
            return True

        async def report(ended):
            reports.append((ended.change.command, ended.result))

        class Cancelling(Backend):
            async def _events(self, request):
                task = asyncio.create_task(request.run_tool("touch", {"name": "a"}))
                await asyncio.to_thread(disk.started.wait, WAIT)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                disk.go_on.set()
                await request.run_tool("touch", {"name": "b"})
                yield Done("")

        async for _ in Cancelling().ask("a", yes, report=report):
            pass

    asyncio.run(run())
    assert reports == [
        ("touch a", None),
        ("touch b", ToolResult("Created b. password=[hidden]")),
    ]
    assert server._result("1", None)["outcome"] == "unknown"
