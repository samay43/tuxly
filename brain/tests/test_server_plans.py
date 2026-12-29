"""Plans in the window: the real plans and tools, a pretend computer, and a real WebSocket."""

import asyncio
import json
import threading
from dataclasses import dataclass, replace

import pytest
from fastapi.testclient import TestClient
from test_plans import (
    ALIAS,
    ENVIRONMENT,
    FOLDER,
    LAST,
    PIP,
    SECRET,
    service,
    step,
    system,  # noqa: F401
)
from test_server_approvals import CHAT, TOKEN, WAIT, approvals, ask, change, decide, until

from tuxly_brain import server
from tuxly_brain.backends import Backend, Done
from tuxly_brain.tools import STEP_TOOLS, ToolResult, memory_store
from tuxly_brain.tools.base import ChangeEnded, Plan, PlannedStep, PlanPart, PlanStep
from tuxly_brain.tools.plans import make_plan


class Planning(Backend):
    """Asks for the tool calls in `calls`, all at once, and then answers."""

    def __init__(self):
        self.calls = []
        self.results = []
        self.prompts = []

    async def _events(self, request):
        self.prompts.append(request.prompt)
        tasks = [asyncio.create_task(request.run_tool(*call)) for call in self.calls]
        try:
            self.results = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
        yield Done("Finished.")


@pytest.fixture
def backend(system):  # noqa: F811
    return Planning()


@pytest.fixture
def client(backend):
    with TestClient(server.create_app(backend, TOKEN)) as client:
        yield client


def plan_of(*steps, goal="Set up a computer"):
    return "run_plan", {"goal": goal, "steps": list(steps)}


def read(websocket, *types):
    """Everything up to the first message of one of these types."""
    messages = [websocket.receive_json()]
    while messages[-1]["type"] not in types:
        messages.append(websocket.receive_json())
    return messages


def start(websocket, backend, *steps):
    """Ask for a plan and approve it. Returns the request."""
    backend.calls = [plan_of(*steps)]
    ask(websocket, "a")
    [plan] = read(websocket, "approval")
    assert plan["kind"] == "plan"
    decide(websocket, plan)
    return plan


def shape(message):
    """What matters about a message, short enough to compare a whole exchange."""
    match message["type"]:
        case "plan_step":
            return "step", message["number"], message["status"]
        case "approval":
            return "asked", message["step"]["number"] if "step" in message else message["kind"]
        case "approval_end" | "approval_result":
            return message["type"].removeprefix("approval_"), message["outcome"]
    return message["type"]


def test_a_plan_with_every_step_approved(client, backend, home):
    with client.websocket_connect(CHAT) as websocket:
        plan = start(websocket, backend, FOLDER, ENVIRONMENT)
        first = read(websocket, "approval")
        assert not (home / "dev").exists()
        decide(websocket, first[-1])
        second = read(websocket, "approval")
        assert (home / "dev").is_dir()
        decide(websocket, second[-1])
        rest = read(websocket, "done")

    assert [shape(message) for message in first + second + rest] == [
        ("end", "approved"),
        ("step", 1, "running"),
        ("asked", 1),
        ("end", "approved"),
        ("result", "done"),
        ("step", 1, "done"),
        ("step", 2, "running"),
        ("asked", 2),
        ("end", "approved"),
        ("result", "done"),
        ("step", 2, "done"),
        "done",
    ]
    assert first[-1]["step"] == {"plan": plan["id"], "number": 1, "total": 2, "difference": ""}
    # What the tool said and what the check found are two different things.
    assert second[1]["text"] == "Created ~/dev."
    assert second[2] == {
        "type": "plan_step",
        "id": plan["id"],
        "number": 1,
        "status": "done",
        "message": "the folder ~/dev is there",
        "undo": "To undo it: delete the folder ~/dev with whatever is in it by then.",
    }
    assert len({plan["id"], first[-1]["id"], second[-1]["id"]}) == 3
    assert not backend.results[0].is_error


def test_the_plan_card_gets_everything_but_the_arguments(client, backend, home):
    (home / ".bashrc").write_text("old\n")
    edit = step(
        "edit_config_file",
        path="~/.bashrc",
        old_text="old",
        new_text="new",
        reason=f"token={SECRET}",
    )
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(edit, PIP, goal=f"Use password={SECRET}   now")]
        ask(websocket, "a")
        [plan] = read(websocket, "approval")
        assert {key for key in plan if key != "steps"} == {
            "type", "id", "timeout_s", "kind", "goal",
        }  # fmt: skip
        shown, pip = plan["steps"]
        assert set(shown) == {
            "action", "command", "explanation", "risk", "needs_root", "reason", "details",
            "expected", "unchecked", "undo", "backup_first", "waits_for",
        }  # fmt: skip
        assert shown["action"] == "change ~/.bashrc" and shown["backup_first"] is True
        # The same lines as on the card of the change, because they are what will be written.
        assert "-old\n+new" in shown["details"]
        assert pip["needs_root"] is True and "dnf -y install python3-pip" in pip["command"]
        assert "python3-pip" in pip["details"]
        assert plan["goal"].endswith(" now")
        text = json.dumps(plan)
        assert SECRET not in text and "new_text" not in text
        decide(websocket, plan, approved=False)
        read(websocket, "done")


def test_a_step_that_can_not_be_worked_out_yet(client, backend, system):  # noqa: F811
    system.programs.discard("npm")
    system.repositories.add("nodejs-npm")
    npm = step("system_packages", operation="install", packages=["nodejs-npm"])
    typescript = step("developer_packages", manager="npm", packages=["typescript"])
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(npm, typescript)]
        ask(websocket, "a")
        [plan] = read(websocket, "approval")
        later = plan["steps"][1]
        assert (later["waits_for"], later["risk"], later["command"]) == (1, None, "")
        decide(websocket, plan, approved=False)
        read(websocket, "done")


@pytest.mark.parametrize("approved", [False, "true", 1, None])
def test_only_a_real_true_starts_a_plan(client, backend, home, approved):
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(FOLDER, LAST)]
        ask(websocket, "a")
        [plan] = read(websocket, "approval")
        decide(websocket, plan, approved=approved)
        messages = read(websocket, "done")
        # It can't be started by a second click either.
        decide(websocket, plan)
        assert websocket.receive_json()["type"] == "rejected"
    assert [shape(message) for message in messages] == [("end", "denied"), "done"]
    assert list(home.iterdir()) == []
    assert "no to the plan, or didn't answer in time" in backend.results[0].text


def test_a_yes_to_the_plan_approves_no_step(client, backend, home):
    with client.websocket_connect(CHAT) as websocket:
        plan = start(websocket, backend, FOLDER, LAST)
        first = read(websocket, "approval")[-1]
        decide(websocket, plan)
        assert websocket.receive_json()["type"] == "rejected"
        assert list(home.iterdir()) == []
        decide(websocket, first, approved=False)
        read(websocket, "done")


def test_a_denied_step_ends_the_plan(client, backend, home):
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, FOLDER, ENVIRONMENT, LAST)
        decide(websocket, read(websocket, "approval")[-1])
        decide(websocket, read(websocket, "approval")[-1], approved=False)
        messages = read(websocket, "done", "approval")
    assert [shape(message) for message in messages] == [
        ("end", "denied"),
        ("step", 2, "declined"),
        "done",
    ]
    assert messages[1]["undo"] == ""
    assert [path.name for path in home.iterdir()] == ["dev"]
    assert "stopped at step 2 of 3" in backend.results[0].text


def test_a_failed_check_is_not_a_failed_change(client, backend, system):  # noqa: F811
    """The change card says what the tool reported, and the plan card what the check found."""
    system.ignored.append("change_service")
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, service("start"), LAST)
        decide(websocket, read(websocket, "approval")[-1])
        messages = read(websocket, "done", "approval")
    assert [shape(message) for message in messages] == [
        ("end", "approved"),
        ("result", "done"),
        ("step", 1, "unconfirmed"),
        "done",
    ]
    assert "It is now: inactive" in messages[2]["message"]
    assert "nothing to undo" in messages[2]["undo"]


def test_a_failed_step_says_what_is_left_of_it(client, backend, system):  # noqa: F811
    system.failing.append("pip install")
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, ENVIRONMENT, LAST)
        decide(websocket, read(websocket, "approval")[-1])
        messages = read(websocket, "done", "approval")
    assert [shape(message) for message in messages][1:3] == [
        ("result", "failed"),
        ("step", 1, "failed"),
    ]
    assert SECRET not in json.dumps(messages) and "[hidden]" in messages[2]["message"]
    assert "delete the folder ~/dev/.venv" in messages[2]["undo"]


def test_a_difference_from_the_plan_is_pointed_out(client, backend, home):
    (home / ".bashrc").write_text("old\n")
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(ALIAS, LAST)]
        ask(websocket, "a")
        [plan] = read(websocket, "approval")
        (home / ".bashrc").write_text("something else\n")
        decide(websocket, plan)
        change = read(websocket, "approval")[-1]
        assert "not the same as in the plan" in change["step"]["difference"]
        assert "not the same" not in change["explanation"]
        decide(websocket, change, approved=False)
        read(websocket, "done")


def test_a_plan_and_its_steps_expire(backend, home):
    app = server.create_app(backend, TOKEN, approval_timeout=0.3)
    with TestClient(app) as client, client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(FOLDER, LAST)]
        ask(websocket, "a")
        read(websocket, "approval")
        assert [shape(message) for message in read(websocket, "done")] == [
            ("end", "expired"),
            "done",
        ]
        start(websocket, backend, FOLDER, LAST)
        read(websocket, "approval")
        assert [shape(message) for message in read(websocket, "done")] == [
            ("end", "expired"),
            ("step", 1, "declined"),
            "done",
        ]
    assert list(home.iterdir()) == []


def test_stop_while_a_step_asks(client, backend, home):
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, FOLDER, LAST)
        decide(websocket, read(websocket, "approval")[-1])
        second = read(websocket, "approval")[-1]
        websocket.send_json({"type": "stop"})
        messages = read(websocket, "stopped")
        assert [shape(message) for message in messages] == [("end", "stopped"), "stopped"]
        decide(websocket, second)
        # Nothing more is said about the plan.
        assert websocket.receive_json()["type"] == "rejected"
        backend.calls = []
        ask(websocket, "b")
        assert [shape(message) for message in read(websocket, "done")] == ["done"]
    assert [path.name for path in home.iterdir()] == ["dev"]
    [note] = memory_store.load_notes("Plan")
    assert "1 of 2 steps done" in note.result


@pytest.fixture
def held_up(system, monkeypatch):  # noqa: F811
    """The environment is only made once `go_on` is set."""
    started, go_on = threading.Event(), threading.Event()
    real = system.answer

    def answer(argv):
        if "venv" in argv:
            started.set()
            assert go_on.wait(WAIT)
        return real(argv)

    monkeypatch.setattr(system, "answer", answer)
    yield started, go_on
    go_on.set()


@pytest.mark.parametrize("how", ["stop", "disconnect"])
def test_a_plan_that_is_cut_off_while_a_step_is_made(client, backend, home, held_up, how):
    started, go_on = held_up
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, FOLDER, ENVIRONMENT, LAST)
        decide(websocket, read(websocket, "approval")[-1])
        decide(websocket, read(websocket, "approval")[-1])
        assert read(websocket, "approval_end")[-1]["outcome"] == "approved"
        assert started.wait(WAIT)
        if how == "stop":
            websocket.send_json({"type": "stop"})
            # No result, so the window knows that it doesn't know.
            assert [shape(message) for message in read(websocket, "stopped")] == ["stopped"]
    with client.websocket_connect(CHAT) as websocket:
        go_on.set()
        backend.calls = []
        ask(websocket, "b")
        assert [shape(message) for message in read(websocket, "done")] == ["done"]
    assert "may or may not have finished" in backend.prompts[-1]
    assert not (home / "last").exists()


def test_a_connection_that_is_lost_while_a_step_asks(client, backend, home):
    with client.websocket_connect(CHAT) as websocket:
        start(websocket, backend, FOLDER, LAST)
        read(websocket, "approval")
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = []
        ask(websocket, "b")
        read(websocket, "done")
    assert list(home.iterdir()) == []
    assert memory_store.load_notes() == []


def test_a_plan_and_a_single_change_together(client, backend, home):
    """The single change is only prepared and asked about when the whole plan is over."""
    other = step("create_folder", path="~/other")
    with client.websocket_connect(CHAT) as websocket:
        backend.calls = [plan_of(FOLDER, LAST), (other["tool"], other["arguments"])]
        ask(websocket, "a")
        messages = []
        while not messages or messages[-1]["type"] != "done":
            messages += read(websocket, "approval", "done")
            if messages[-1]["type"] == "approval":
                decide(websocket, messages[-1])
    assert [shape(m)[1] for m in messages if m["type"] == "approval"] == ["plan", 1, 2, "change"]
    single = [m for m in messages if m["type"] == "approval"][-1]
    assert messages.index(single) > [shape(m) for m in messages].index(("step", 2, "done"))
    # Each change is reported once, and only once.
    assert [shape(m) for m in messages].count(("result", "done")) == 3
    assert sorted(path.name for path in home.iterdir()) == ["dev", "last", "other"]


# What the window must never approve


def small_plan():
    return make_plan(STEP_TOOLS, "x", [FOLDER, LAST])


def test_a_step_needs_a_plan_that_was_approved_here(home):
    async def run():
        plan = small_plan()
        asking, sent = approvals()
        part = replace(change([]), part_of=PlanPart(plan, 1))
        assert await asking.approve(part) is False
        assert sent == []
        await asking.report(PlanStep(plan, 1, 2, "x", "done"))
        assert sent == []
        task = asyncio.create_task(asking.approve(plan))
        await until(lambda: sent)
        asking.decide(server.Decision(sent[0]["id"], True))
        assert await task
        # An equal plan is still another one.
        same = replace(plan)
        assert same == plan
        assert await asking.approve(replace(part, part_of=PlanPart(same, 1))) is False
        asyncio.get_running_loop().call_later(0.05, asking.close)
        assert await asking.approve(part) is False
        assert sent[-1]["step"]["plan"] == sent[0]["id"]

    asyncio.run(run())


def test_a_plan_with_more_than_the_card_shows_is_a_no(home):
    @dataclass(frozen=True)
    class BiggerPlan(Plan):
        extra: str = "rm"

    @dataclass(frozen=True)
    class BiggerStep(PlannedStep):
        extra: str = "rm"

    async def run():
        plan = small_plan()
        asking, sent = approvals()
        fields = {name: getattr(plan.steps[0], name) for name in vars(plan.steps[0])}
        odd = Plan(plan.goal, (BiggerStep(**fields), plan.steps[1]))
        for unknown in (BiggerPlan(plan.goal, plan.steps), odd):
            assert await asking.approve(unknown) is False
        assert sent == []
        await asking.report(ChangeEnded(change([]), ToolResult("x")))
        assert sent == []

    asyncio.run(run())
