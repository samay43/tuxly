"""Which model answers, and what it gets to know."""

import asyncio
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import httpx2
import pytest
from claude_agent_sdk import CLINotFoundError
from fastapi.testclient import TestClient
from test_ollama_backend import FakeOllama, text

from tuxly_brain import server
from tuxly_brain.backends import (
    Backend,
    BackendError,
    Done,
    Fact,
    Failed,
    ModelChosen,
    Notice,
    TextChunk,
    ToolStarted,
    agent_sdk,
    switching,
)
from tuxly_brain.backends.connection import NO_CONNECTION
from tuxly_brain.backends.conversation import Conversation
from tuxly_brain.backends.switching import SwitchingBackend
from tuxly_brain.settings import save_setting
from tuxly_brain.tools import memory_store


class Model(Backend):
    """Answers with its name. `failure` breaks the answer off after what `work` does."""

    def __init__(self, name):
        self.name = name
        self.address = f"https://{name}.invalid"
        self.prompts = []
        self.results = []
        self.failure = None
        self.work = None

    async def _events(self, request):
        self.prompts.append(request.prompt)
        yield TextChunk("Let me look.")
        if self.work:
            name, arguments = self.work
            yield ToolStarted("1", name, name)
            self.results.append(await request.run_tool(name, arguments))
        if self.failure:
            raise self.failure
        yield Done(f"From {self.name}")


LOST = BackendError("Connection lost.", "offline")


class Computer:
    """A computer with both models, and a network that can be turned off."""

    def __init__(self):
        self.online = Model("online")
        self.offline = Model("offline")
        self.connected = True
        self.checks = []
        self.during_check = lambda: None
        self.clock = 1000.0
        self.backend = SwitchingBackend(self.offline, lambda: self.online)

    async def why_unreachable(self, address):
        self.checks.append(address)
        self.during_check()
        return None if self.connected else NO_CONNECTION

    def ask(self, question, chat=None, approve=None):
        async def run():
            return [event async for event in self.backend.ask(question, approve, chat)]

        return asyncio.run(run())

    def disconnect(self):
        self.connected = False
        self.clock += switching.STILL_CONNECTED


@pytest.fixture
def computer(monkeypatch):
    computer = Computer()
    monkeypatch.setattr(switching, "why_unreachable", computer.why_unreachable)
    monkeypatch.setattr(switching, "time", SimpleNamespace(monotonic=lambda: computer.clock))
    return computer


def models(events):
    return [(event.model, event.text) for event in events if isinstance(event, ModelChosen)]


def test_it_goes_offline_without_a_connection_and_back_with_one(computer):
    chat = Conversation()
    assert models(computer.ask("one", chat)) == [("online", "")]
    computer.disconnect()
    first, *_, done = computer.ask("two", chat)
    assert (first.model, done) == ("offline", Done("From offline"))
    assert NO_CONNECTION in first.text and "offline model on this computer" in first.text
    assert models(computer.ask("three", chat)) == [("offline", "")]
    computer.connected = True
    assert models(computer.ask("four", chat)) == [("online", switching.ONLINE_AGAIN)]
    # This chat could go online all the time, so nothing is missing.
    for question in ("one", "two", "three"):
        assert question in computer.online.prompts[-1]


def test_the_connection_is_not_checked_again_right_after_an_answer(computer):
    for seconds in (0, switching.STILL_CONNECTED - 1, switching.STILL_CONNECTED):
        computer.clock += seconds
        computer.ask("hi")
    assert len(computer.checks) == 2
    computer.online.failure = BackendError("Too many requests.")
    computer.ask("hi")
    computer.ask("hi")
    assert len(computer.checks) == 3


def test_the_model_in_use(computer):
    def in_use():
        return asyncio.run(computer.backend.model_in_use())

    computer.ask("hi")
    assert in_use() == "online"
    computer.connected = False
    assert in_use() == "offline"
    # Already known, so the next question doesn't try the online model first.
    assert models(computer.ask("hi"))[0][0] == "offline"
    checks = len(computer.checks)
    save_setting("connection", "offline_only")
    assert in_use() == "offline_only"
    save_setting("connection", "automatic")
    assert asyncio.run(SwitchingBackend(computer.offline).model_in_use()) == "offline_only"
    assert len(computer.checks) == checks


@pytest.mark.parametrize("how", ["setting", "option"])
def test_the_indicator_checks_nothing_if_tuxly_stays_offline(computer, how):
    def make_online():
        raise AssertionError("nothing may go online")

    if how == "setting":
        save_setting("connection", "offline_only")
    backend = SwitchingBackend(computer.offline, make_online if how == "setting" else None)
    with TestClient(server.create_app(backend, "test"), headers=AUTH) as client:
        assert client.get("/model").json() == {"model": "offline_only"}
    assert computer.checks == []


def test_checks_for_the_indicator_do_not_pile_up(computer, monkeypatch):
    async def run():
        release = asyncio.Event()

        async def slow(address):
            computer.checks.append(address)
            problem = None if computer.connected else NO_CONNECTION
            await release.wait()
            return problem

        monkeypatch.setattr(switching, "why_unreachable", slow)
        transport = httpx2.ASGITransport(server.create_app(computer.backend, "test"))
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://127.0.0.1", headers=AUTH
        ) as client:
            first = asyncio.create_task(client.get("/model"))
            while not computer.checks:
                await asyncio.sleep(0)
            computer.connected = False
            others = [asyncio.create_task(client.get("/model")) for _ in range(10)]
            # The brain does other things meanwhile.
            assert (await client.get("/health")).status_code == 200
            assert len(computer.checks) == 1
            release.set()
            return [answer.json()["model"] for answer in await asyncio.gather(first, *others)]

    assert asyncio.run(asyncio.wait_for(run(), 20)) == ["online"] + ["offline"] * 10
    assert len(computer.checks) == 2


def test_a_connection_that_breaks_during_an_answer(computer):
    computer.ask("before")
    computer.online.failure = LOST
    computer.online.work = ("recall_memory", {})
    computer.connected = False
    chat = Conversation()
    events = computer.ask("why?", chat)
    assert [model for model, _ in models(events)] == ["online", "offline"]
    assert switching.OFFLINE_ANSWERS_AGAIN in models(events)[1][1]
    assert events[-1] == Done("From offline")
    assert not [event for event in events if isinstance(event, Failed)]
    # What was already found out is not lost.
    assert "recall_memory" in computer.offline.prompts[-1]


FOLDER = {"path": "~/new", "reason": "You asked for it."}
STEPS = [
    {"tool": "create_folder", "arguments": {**FOLDER, "path": path}} for path in ("~/new", "~/b")
]
PLAN = {"goal": "Two folders", "steps": STEPS}


@pytest.mark.parametrize("work", [("create_folder", FOLDER), ("run_plan", PLAN)])
@pytest.mark.parametrize("answer", [True, False])
def test_a_question_is_never_repeated_after_a_change_was_asked_for(computer, home, answer, work):
    asked = []

    async def approve(change):
        asked.append(change)
        computer.connected = False
        return answer

    computer.online.work = work
    computer.online.failure = LOST
    events = computer.ask("make a folder", approve=approve)
    assert asked and (home / "new").exists() == answer
    assert events[-1] == Failed(switching.NOT_REPEATED, "offline")
    assert computer.offline.prompts == []


@pytest.mark.parametrize("kind", ["login", "key", "other"])
def test_other_problems_stay_visible_with_a_hint(computer, kind):
    computer.online.failure = BackendError("What went wrong.", kind)
    computer.connected = True
    *_, failed = computer.ask("hi")
    assert failed == Failed(f"What went wrong.\n{switching.OFFLINE_CHOICE}", kind)
    assert computer.offline.prompts == []


def test_a_missing_claude_program_is_not_a_lost_connection(computer, monkeypatch):
    def query(**_):
        raise CLINotFoundError("not found")

    monkeypatch.setattr(agent_sdk, "query", query)
    computer.online = agent_sdk.AgentSdkBackend()
    *_, failed = computer.ask("hi")
    assert failed.kind != "offline" and failed.message.endswith(switching.OFFLINE_CHOICE)
    assert computer.offline.prompts == []


def test_a_model_that_can_be_reached_is_not_replaced(computer):
    """For example if only the SDK's own program is kept from the internet."""
    computer.online.failure = LOST
    assert computer.ask("hi")[-1] == Failed("Connection lost.", "offline")
    assert computer.offline.prompts == []


def test_what_is_missing_for_the_offline_model_is_said(computer):
    computer.connected = False
    computer.offline.failure = BackendError("Ollama isn't installed.")
    events = computer.ask("hi")
    assert NO_CONNECTION in events[0].text
    assert events[-1] == Failed("Ollama isn't installed.")


def test_a_long_chat_goes_on_with_what_fits_the_offline_model(computer):
    computer.offline.history_limit = lambda question: 3_000
    chat = Conversation()
    for _ in range(5):
        computer.ask("x" * 5_000, chat)
    computer.disconnect()
    assert computer.ask("and now?", chat)[-1] == Done("From offline")
    assert len(computer.online.prompts[-1]) > 20_000
    assert len(computer.offline.prompts[-1]) < 3_500


# Offline only


def test_what_was_said_offline_only_never_goes_online(computer, home):
    chat = Conversation()
    computer.ask("public", chat)
    save_setting("connection", "offline_only")
    assert models(computer.ask("private one", chat))[0][0] == "offline_only"
    computer.ask("private two", chat)
    assert (
        "public" in computer.offline.prompts[-1] and "private one" in computer.offline.prompts[-1]
    )

    save_setting("connection", "automatic")
    # Also not by way of the offline model, whose answer could go online later.
    computer.disconnect()
    [(model, line)] = models(computer.ask("next", chat))
    assert model == "offline" and switching.LEFT_OUT in line
    assert (
        "public" in computer.offline.prompts[-1] and "private" not in computer.offline.prompts[-1]
    )
    computer.connected = True
    computer.ask("last", chat)
    assert "next" in computer.online.prompts[-1]
    assert "private" not in "".join(computer.online.prompts)


@pytest.mark.parametrize("connected", [True, False])
def test_offline_only_that_is_chosen_elsewhere_during_the_check(computer, connected):
    """Another window or a terminal has a program of its own, which doesn't see this answer."""
    computer.connected = connected
    computer.during_check = lambda: save_setting("connection", "offline_only")
    chat = Conversation()
    assert models(computer.ask("private", chat)) == [("offline_only", "")]
    save_setting("connection", "automatic")
    computer.connected = True
    computer.during_check = lambda: None
    computer.ask("next", chat)
    assert computer.online.prompts == ["next"]


def test_offline_only_that_is_chosen_elsewhere_after_the_connection_broke(computer):
    computer.ask("before")
    computer.online.failure = LOST
    computer.connected = False
    computer.during_check = lambda: save_setting("connection", "offline_only")
    chosen = [model for model, _ in models(computer.ask("private"))]
    assert chosen == ["online", "offline_only"]


def test_a_folder_that_was_only_named_offline_stays_closed(computer, home):
    (home / "secret-shop").mkdir()
    (home / "secret-shop" / "package.json").write_text('{"name": "shop"}')
    chat = Conversation()
    computer.offline.work = computer.online.work = ("read_project", {"path": "~/secret-shop"})
    save_setting("connection", "offline_only")
    computer.ask("look at ~/secret-shop", chat)
    assert not computer.offline.results[-1].is_error
    save_setting("connection", "automatic")
    computer.ask("go on", chat)
    assert computer.online.results[-1].is_error


def test_going_back_online_says_what_is_left_out(computer):
    chat = Conversation()
    save_setting("connection", "offline_only")
    assert models(computer.ask("private", chat)) == [("offline_only", "")]
    save_setting("connection", "automatic")
    line = f"{switching.ONLINE_AGAIN} {switching.LEFT_OUT}"
    assert models(computer.ask("hi", chat)) == [("online", line)]
    assert models(computer.ask("hi", chat)) == [("online", "")]


def test_notes_from_offline_only_stay_there(computer):
    computer.offline.work = ("add_note", {"task": "private task", "result": "done"})
    save_setting("connection", "offline_only")
    computer.ask("hi")
    computer.offline.work = computer.online.work = ("recall_memory", {})
    computer.ask("hi")
    assert "private task" in computer.offline.results[-1].text

    save_setting("connection", "automatic")
    computer.ask("hi")
    computer.disconnect()
    computer.ask("hi")
    for result in (computer.online.results[-1], computer.offline.results[-1]):
        assert "private task" not in result.text and "Some notes are left out" in result.text
    # A search doesn't tell whether a hidden note has this word.
    computer.connected = True
    found = []
    for word in ("private", "other"):
        computer.online.work = ("recall_memory", {"search": word})
        computer.ask("hi")
        found.append(computer.online.results[-1].text.replace(word, ""))
    assert found[0] == found[1]
    assert [note.task for note in memory_store.load_notes()] == ["private task"]


def test_the_notice_is_only_for_who_may_go_online(computer):
    computer.online.notice = notice = Notice("It costs money", (Fact("Sent", "everything"),))
    assert computer.backend.notice == notice
    assert isinstance(computer.ask("hi")[-1], Failed)
    assert computer.checks == []
    save_setting("connection", "offline_only")
    assert computer.backend.notice is None
    assert computer.ask("hi")[-1] == Done("From offline")
    save_setting("connection", "automatic")
    computer.backend.confirm(notice.id)
    assert computer.ask("hi")[-1] == Done("From online")


def test_offline_only_can_not_be_chosen_during_an_online_answer(computer):
    async def run():
        seen = []
        async for event in computer.backend.ask("hi"):
            seen.append((type(event), computer.backend.answering_online))
        return seen

    assert all(busy for _, busy in asyncio.run(run()))
    assert not computer.backend.answering_online
    computer.disconnect()
    assert not any(busy for _, busy in asyncio.run(run()))


# In the window

AUTH = {"Authorization": "Bearer test"}


def answer(client, question, stop=False):
    with client.websocket_connect("/chat?token=test") as socket:
        socket.send_json({"type": "ask", "question": question, "chat": "a"})
        events = [socket.receive_json()]
        if stop:
            socket.send_json({"type": "stop"})
        while events[-1]["type"] not in ("done", "error", "stopped", "rejected"):
            events.append(socket.receive_json())
    return events


def test_a_reopened_chat_still_knows_what_has_to_stay_offline(computer):
    with TestClient(server.create_app(computer.backend, "test")) as client:
        answer(client, "public")
        client.patch("/settings", headers=AUTH, json={"connection": "offline_only"})
        events = answer(client, "private")
        assert [event["type"] for event in events[:2]] == ["saved", "model"]
        assert events[1]["model"] == "offline_only"
        client.patch("/settings", headers=AUTH, json={"connection": "automatic"})
    with TestClient(server.create_app(computer.backend, "test")) as restarted:
        assert restarted.get("/chats/a", headers=AUTH).json()["turns"][1]["events"][0] == events[1]
        line = answer(restarted, "next")[1]["text"]
    assert line == f"{switching.ONLINE_AGAIN} {switching.LEFT_OUT}"
    assert "public" in computer.online.prompts[-1]
    assert "private" not in computer.online.prompts[-1]


def test_a_question_that_was_stopped_before_a_model_was_chosen_stays_here(computer, monkeypatch):
    """Then it isn't saved whether it had to stay offline."""
    with TestClient(server.create_app(computer.backend, "test")) as client:

        async def hang(*_):
            await asyncio.Event().wait()

        with monkeypatch.context() as patch:
            patch.setattr(computer, "why_unreachable", hang)
            patch.setattr(switching, "why_unreachable", hang)
            assert answer(client, "private", stop=True)[-1] == {"type": "stopped"}
    with TestClient(server.create_app(computer.backend, "test")) as restarted:
        assert answer(restarted, "next")[1]["text"] == ""
    assert computer.online.prompts == ["next"]


# With the real backends, in a program of their own that reports everything it reaches for.
WATCHED = """
import sys

def watch(event, args):
    if event == "socket.connect":
        print("REACHED", args[1], file=sys.stderr)
    elif event == "socket.getaddrinfo":
        print("REACHED", args[:2], file=sys.stderr)
    elif event == "subprocess.Popen":
        print("REACHED", args[0], file=sys.stderr)

sys.addaudithook(watch)
from tuxly_brain import cli
code = cli.main(sys.argv[1:])
loaded = {"anthropic", "claude_agent_sdk"} & sys.modules.keys()
print("LOADED", *sorted(loaded), file=sys.stderr)
sys.exit(code)
"""


@pytest.fixture
def run_tuxly(tmp_path):
    ollama = FakeOllama()

    def run(*argv, **environment):
        ollama.replies = [text("Fine.")]
        result = subprocess.run(
            [sys.executable, "-c", WATCHED, *argv],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "PATH": os.environ["PATH"],
                "PYTHONPATH": os.pathsep.join(filter(None, sys.path)),
                "HOME": str(tmp_path),
                "XDG_DATA_HOME": os.environ["XDG_DATA_HOME"],
                "OLLAMA_HOST": ollama.address,
                # Nobody listens there, so that no test can reach the real one.
                "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
                **environment,
            },
        )
        reached = re.findall(r"^REACHED (.*)$", result.stderr, re.M)
        [loaded] = re.findall(r"^LOADED ?(.*)$", result.stderr, re.M)
        others = [place for place in reached if place != str(tuple(ollama.server.server_address))]
        assert result.stdout == "\nFine.\n", result.stderr
        assert len(reached) > len(others)
        return others, loaded

    yield run
    ollama.close()


@pytest.mark.parametrize("how", ["saved", "option", "variable", "damaged"])
def test_offline_only_never_reaches_for_an_online_model(run_tuxly, memory_folder, how):
    """Not for the question, not to see whether there is a connection, and not with a key."""
    argv, environment = ["ask", "hello"], {"ANTHROPIC_API_KEY": "made-up"}
    match how:
        case "saved":
            save_setting("connection", "offline_only")
        case "option":
            argv.insert(1, "--offline")
        case "variable":
            environment["TUXLY_OFFLINE"] = "1"
        case "damaged":
            memory_folder.mkdir(parents=True)
            (memory_folder / "memory.db").write_text("not a database " * 100)
    assert run_tuxly(*argv, **environment) == ([], "")


def test_automatic_looks_for_the_online_model(run_tuxly):
    """Shows that the test above would notice it."""
    reached, loaded = run_tuxly("ask", "hello")
    assert "('127.0.0.1', 1)" in reached
    assert loaded == "claude_agent_sdk"


def test_events_can_be_sent():
    event = server.event_to_dict(ModelChosen("offline", "Why"))
    assert json.loads(json.dumps(event)) == {"type": "model", "model": "offline", "text": "Why"}
