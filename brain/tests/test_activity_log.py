"""The activity log, from the tools to the file, the terminal and the window's endpoints."""

import asyncio
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_plans import (
    ALIAS,
    ENVIRONMENT,
    FOLDER,
    LAST,
    PIP,
    User,
    carry_out,
    step,
    system,  # noqa: F401
)

from tuxly_brain import activity, cli, server
from tuxly_brain.backends import Backend, Done
from tuxly_brain.backends.base import Fact, Notice
from tuxly_brain.tools import (
    STEP_TOOLS,
    TOOLS,
    Change,
    ChangeEnded,
    ChangeTool,
    ToolFailed,
    ToolRefused,
    disk_health,
    memory_store,
    root_helper,
    use_tool,
)
from tuxly_brain.tools.activity_log import (
    ActivityLogError,
    Entry,
    Recorded,
    Recording,
    load,
    log_path,
    record_change,
)
from tuxly_brain.tools.base import NotConfirmed, NothingDone

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
# Put together here, so that no scan takes them for real ones.
FAKE = {
    "github": "gh" + "p_" + "a1B2" * 9,
    "openai": "sk" + "-" + "c3D4" * 8,
    "word": "hunter2" * 2,
    "long": "Zz9" * 14,
}


class Tool:
    """A change tool whose change does whatever a test wants."""

    def __init__(self, monkeypatch):
        self.made = []
        self.do = lambda: "Fine."
        self.fields = {}
        tool = ChangeTool(
            name="touch",
            description="",
            progress="",
            finished="",
            input_schema={"properties": {}, "required": []},
            plan=self.plan,
        )
        monkeypatch.setitem(TOOLS, "touch", tool)

    def plan(self):
        def make():
            self.made.append(1)
            return self.do()

        change = Change("touch a", "Creates a.", "low", False, make, reason="You asked for it.")
        return replace(change, **self.fields)

    def use(self, user=None):
        user = user or User()
        return asyncio.run(use_tool("touch", {}, user.approve, user.report)), user


@pytest.fixture
def tool(monkeypatch):
    return Tool(monkeypatch)


def fail(error):
    def do():
        raise error

    return do


def only():
    [action] = load()
    return action


@pytest.fixture
def lock(monkeypatch):
    """Another program that keeps the log busy, so that nothing can be saved."""
    monkeypatch.setattr("tuxly_brain.tools.activity_log.BUSY_TIMEOUT_S", 0)
    others = []

    def take(*_):
        # In any thread, because a change is made in one.
        other = sqlite3.connect(log_path(), isolation_level=None, check_same_thread=False)
        other.execute("BEGIN EXCLUSIVE")
        others.append(other)

    def release():
        while others:
            others.pop().close()

    take.release = release
    yield take
    release()


# What only reads, and is asked about because it needs the password


@pytest.fixture
def reading(monkeypatch):
    """The health of a disk, with an answer that a test can choose, and no real disk behind it."""
    monkeypatch.setattr(disk_health, "is_there", lambda program: True)
    monkeypatch.setattr(disk_health, "check_helper", lambda action: None)
    monkeypatch.setattr(disk_health, "_disks", lambda: {"sda": {}})

    def read(helper=None, user=None):
        message = json.dumps({"exit_status": 0, "report": {"smart_status": {"passed": True}}})
        monkeypatch.setattr(
            disk_health, "ask_helper", helper or (lambda *_, **__: root_helper.Reply(message))
        )
        user = user or User()
        arguments = {"disk": "sda", "reason": "You asked for it."}
        return asyncio.run(use_tool("disk_health", arguments, user.approve, user.report))

    return read


def is_only_a_reading(client):
    """In the terminal, in an export and in the window."""
    action = only()
    assert action.entry.only_reads and action.undo == action.entry.old_version == ""
    [sent] = client.get("/activity").json()["actions"]
    assert sent["kind"] == "reading" and sent["undo"] == "" and "only_reads" not in sent
    text = activity.as_text([action])
    assert "  Reading\n" in text and "read" in sent["summary"]
    # The explanation of the tool says that it changes nothing.
    assert "change" not in text.replace(action.entry.explanation, "").lower()
    return action.state


def test_a_reading_is_logged_and_never_called_a_change(reading, client):
    assert not reading().is_error
    assert is_only_a_reading(client) == "done"
    assert activity.describe_state(only()) == "Approved and read"
    assert "/dev/sda" in only().entry.command and only().entry.result


@pytest.mark.parametrize("error", [ToolFailed("No."), NothingDone("No."), ToolRefused("No.")])
def test_a_reading_that_failed(reading, client, error):
    assert reading(lambda *_, **__: fail(error)()).is_error
    assert is_only_a_reading(client) == "failed" and only().entry.nothing_done


def test_a_no_to_a_reading(reading, client):
    assert reading(user=User("smartctl")).is_error
    assert is_only_a_reading(client) == "declined"


def test_a_reading_that_can_not_be_logged(reading, client, lock):
    result = reading(user=User(before=lock))
    lock.release()
    assert result.is_error and "Nothing was read, because" in result.text


@pytest.mark.parametrize("status", ["started", "unknown", "stopped", "done", "failed"])
def test_a_reading_never_has_an_undo(status, client):
    recorded = record_change("disk_health")
    recorded.set(only_reads=True, status=status, process="", undo="delete it", old_version="/a")
    recorded.recording.save()
    is_only_a_reading(client)


# Every way a change can end


def test_a_change_that_is_made(tool):
    during = []

    def do():
        during.append(only())
        return "Fine."

    tool.do = do
    asked = []
    tool.use(User(before=lambda shown: asked.append(only())))
    assert asked[0].state == "asking" and asked[0].entry.decided_at is None
    assert during[0].state == "running" and during[0].entry.ended_at is None
    done = only()
    assert done.state == "done"
    entry = done.entry
    assert (entry.tool, entry.command, entry.result) == ("touch", "touch a", "Fine.")
    assert (entry.explanation, entry.risk, entry.needs_root) == ("Creates a.", "low", False)
    assert entry.reason == "You asked for it."
    assert entry.asked_at <= entry.decided_at <= entry.ended_at
    # The same entry all the time, so an undo can refer to it later.
    assert asked[0].entry.id == during[0].entry.id == entry.id


def test_a_no(tool):
    result, _ = tool.use(User("touch"))
    assert result.is_error and not tool.made
    assert only().state == "declined" and only().entry.ended_at


@pytest.mark.parametrize("answer", [1, "yes", None])
def test_only_a_real_yes_is_logged_as_one(tool, answer):
    async def approve(change):
        return answer

    asyncio.run(use_tool("touch", {}, approve))
    assert only().state == "declined" and not tool.made


@pytest.mark.parametrize(
    ("error", "nothing_done"),
    [(ToolFailed("Broken."), False), (NothingDone("No."), True), (ToolRefused("Not now."), True)],
)
def test_a_failure_claims_only_what_is_certain(tool, error, nothing_done):
    tool.do = fail(error)
    tool.use()
    action = only()
    assert action.state == "failed" and action.entry.nothing_done is nothing_done
    assert str(error) in action.entry.result
    assert ("Nothing was changed" in activity.describe_state(action)) is nothing_done


def test_a_change_that_the_tool_itself_can_not_confirm(tool):
    tool.do = fail(NotConfirmed("vlc is not installed."))
    result, _ = tool.use()
    assert result.is_error
    entry = only().entry
    assert entry.status == "done" and entry.confirmed is False
    assert entry.found == "vlc is not installed." and not entry.nothing_done
    assert "could not confirm" in activity.describe_state(only())


def test_a_crash_is_unknown(tool):
    tool.do = fail(RuntimeError("a bug"))
    with pytest.raises(RuntimeError):
        tool.use()
    assert only().state == "unknown"
    assert "not known" in activity.describe_state(only())


def test_stop_while_asking(tool):
    async def stop():
        asking = asyncio.Event()

        async def approve(change):
            asking.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(use_tool("touch", {}, approve))
        await asking.wait()
        task.cancel()
        await asyncio.wait([task])

    asyncio.run(stop())
    assert only().state == "stopped" and not tool.made


def test_a_change_that_ends_after_the_stop_gets_its_real_end(tool):
    started, go_on = threading.Event(), threading.Event()
    seen = []

    def do():
        started.set()
        assert go_on.wait(5)
        return "Fine."

    tool.do = do

    async def stop():
        task = asyncio.create_task(use_tool("touch", {}, User().approve))
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        await asyncio.wait([task])
        seen.append(await asyncio.to_thread(only))
        go_on.set()

    asyncio.run(stop())
    assert seen[0].state == "running"
    assert only().state == "done" and only().entry.stopped
    assert "after you had stopped" in activity.describe_state(only())


def test_a_stop_before_the_start_means_that_it_never_starts(tool):
    """The yes is there, but the thread that makes the change has not begun yet."""
    recorded = record_change("touch")
    recorded.ask(tool.plan())
    recorded.stop()
    assert recorded.begin() is False
    assert recorded.entry.status == "stopped"


CRASH = """
import asyncio, os, signal, sys
from tuxly_brain.tools import TOOLS, Change, ChangeTool, use_tool

def die():
    os.kill(os.getpid(), signal.SIGKILL)

async def approve(change):
    if sys.argv[1] == "asking":
        die()
    return True

plan = lambda: Change("touch a", "", "low", False, die)
schema = {"properties": {}, "required": []}
TOOLS["touch"] = ChangeTool("touch", "", "", "", schema, plan)
asyncio.run(use_tool("touch", {}, approve))
"""


@pytest.mark.parametrize(("when", "state"), [("asking", "stopped"), ("making", "unknown")])
def test_when_tuxly_is_killed(when, state):
    """With a real process, because nothing in Tuxly gets to run after this."""
    source = str(Path(activity.__file__).parent.parent)
    process = subprocess.run(
        [sys.executable, "-c", CRASH, when], env={**os.environ, "PYTHONPATH": source}, timeout=60
    )
    assert process.returncode == -signal.SIGKILL
    assert only().state == state
    assert only().entry.ended_at is None


def test_a_process_with_the_same_number_is_not_the_same_tuxly(tool):
    tool.use()
    recorded = record_change("touch")
    boot, pid, started = recorded.entry.process.split()
    for process in (f"other {pid} {started}", f"{boot} {pid} 1", "", "nonsense"):
        recorded.set(status="started", process=process)
        assert recorded.recording.save()
        assert load()[0].state == "unknown", process


# Plans


def test_a_plan_has_an_entry_for_each_step(system, home):  # noqa: F811
    system.failing.append("pip install")
    carry_out(FOLDER, ENVIRONMENT, LAST, goal="Set up Python")
    plan = only()
    assert (plan.entry.tool, plan.entry.goal, plan.state) == (
        "run_plan",
        "Set up Python",
        "partial",
    )
    assert [action.state for action in plan.steps] == ["done", "failed", "not_run"]
    assert [action.entry.step for action in plan.steps] == [1, 2, 3]
    assert {action.entry.plan for action in plan.steps} == {plan.entry.id}
    first, second, third = (action.entry for action in plan.steps)
    assert first.confirmed is True and first.undo.startswith("delete the folder ~/dev ")
    assert second.result and second.confirmed is None
    assert third.command and third.asked_at is None


def test_a_finished_plan(system, home):  # noqa: F811
    carry_out(PIP, FOLDER, ENVIRONMENT, ALIAS)
    plan = only()
    assert plan.state == "done" and [action.state for action in plan.steps] == ["done"] * 4
    assert plan.steps[0].entry.needs_root
    assert "python3-pip" in plan.steps[0].entry.details


def test_a_step_that_the_check_did_not_confirm(system, home):  # noqa: F811
    system.ignored.append("install_packages")
    carry_out(PIP, FOLDER)
    first, second = only().steps
    assert first.state == "done" and first.entry.confirmed is False and first.entry.found
    assert "could not confirm" in activity.describe_state(first)
    # Something may be there all the same, but that is not sure to be from Tuxly.
    first = replace(first, entry=replace(first.entry, undo="remove it"))
    assert first.undo.startswith("It is not certain") and first.undo.endswith("Remove it")
    assert second.state == "not_run"


def test_a_no_to_a_plan_and_to_a_step(system, home):  # noqa: F811
    carry_out(FOLDER, LAST, user=User("the plan"))
    carry_out(FOLDER, LAST, user=User("last"))
    second, first = load()
    assert first.state == "declined" and [s.state for s in first.steps] == ["not_run"] * 2
    assert second.state == "partial" and [s.state for s in second.steps] == ["done", "declined"]


def test_a_step_that_can_not_be_made_any_more(system, home):  # noqa: F811
    def before(shown):
        if not isinstance(shown, Change):
            (home / "dev").write_text("a file in its place")

    carry_out(FOLDER, LAST, user=User(before=before))
    first = only().steps[0]
    assert first.state == "failed" and first.entry.nothing_done and first.entry.decided_at is None
    assert activity.describe_state(first) == "It could not be made. Nothing was changed"


def test_a_plan_that_is_stopped_while_a_step_asks(system, home):  # noqa: F811
    async def stop():
        asking = asyncio.Event()

        async def approve(shown):
            if isinstance(shown, Change):
                asking.set()
                await asyncio.Event().wait()
            return True

        plan = {"goal": "x", "steps": [FOLDER, LAST]}
        task = asyncio.create_task(use_tool("run_plan", plan, approve))
        await asking.wait()
        task.cancel()
        await asyncio.wait([task])

    asyncio.run(stop())
    assert only().state == "partial" and only().entry.stopped
    assert [action.state for action in only().steps] == ["stopped", "not_run"]
    assert not (home / "dev").exists()


# An undo that would take away something of the user's


@pytest.mark.parametrize(
    ("error", "state", "words"),
    [
        (NothingDone("It is there already."), "failed", None),
        (ToolRefused("It is there already."), "failed", None),
        (ToolFailed("It broke."), "failed", "It is not certain"),
        (RuntimeError(), "unknown", "It is not certain"),
        (None, "done", "To undo it, if needed: delete the folder ~/dev"),
    ],
)
def test_the_undo_after_a_stop_during_a_step(
    system,  # noqa: F811
    home,
    monkeypatch,
    client,
    error,
    state,
    words,
):
    """The folder is there at the end in every case, but it is not always Tuxly's."""
    started, go_on = threading.Event(), threading.Event()
    create = STEP_TOOLS["create_folder"]

    def plan(**arguments):
        def make():
            started.set()
            assert go_on.wait(5)
            (home / "dev").mkdir()
            if error:
                raise error
            return "Fine."

        return replace(create.plan(**arguments), make=make)

    monkeypatch.setitem(STEP_TOOLS, "create_folder", replace(create, plan=plan))
    seen = []

    async def stop():
        goal = {"goal": "x", "steps": [FOLDER, LAST]}
        task = asyncio.create_task(use_tool("run_plan", goal, User().approve))
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        await asyncio.wait([task])
        # It is saved in the background, so that stopping doesn't take longer.
        async with asyncio.timeout(5):
            while not (step := (await asyncio.to_thread(only)).steps[0]).undo:
                await asyncio.sleep(0.01)
        seen.append(step)
        go_on.set()

    asyncio.run(stop())
    assert seen[0].state == "running" and seen[0].undo.startswith("It is not certain")
    entry = only().steps[0]
    assert entry.state == state
    [plan] = client.get("/activity").json()["actions"]
    assert plan["steps"][0]["undo"] == entry.undo
    text = activity.as_text(load())
    if words:
        assert entry.undo.startswith(words) and "delete the folder ~/dev" in entry.undo
        assert f"Undo: {words}" in text
    else:
        assert "Nothing was changed" in activity.describe_state(entry)
        assert entry.undo == entry.entry.undo == "" and "Undo" not in text


def test_no_undo_if_the_stop_came_before_the_start(system, home, monkeypatch):  # noqa: F811
    """The yes to the second step is there, but its change has not begun yet."""
    begin = Recorded.begin
    monkeypatch.setattr(
        Recorded, "begin", lambda self: self.index != 2 and begin(self) or self.stop()
    )
    tasks = []

    async def stop():
        async def approve(shown):
            if isinstance(shown, Change) and "last" in shown.command:
                asyncio.get_running_loop().call_soon(tasks[0].cancel)
            return True

        goal = {"goal": "x", "steps": [FOLDER, LAST]}
        tasks.append(asyncio.create_task(use_tool("run_plan", goal, approve)))
        await asyncio.wait(tasks)

    asyncio.run(stop())
    first, second = only().steps
    assert first.undo and second.state == "stopped" and second.undo == ""
    [note] = memory_store.load_notes()
    assert "Not started: create the folder ~/last" in note.result


@pytest.mark.parametrize("status", ["waiting", "asking", "declined", "stopped"])
def test_an_entry_that_changed_nothing_never_has_an_undo(status):
    left = {"undo": "delete it", "old_version": "/a", "saved_file": "{}"}
    recorded = record_change("touch")
    recorded.set(status="started", **left)
    recorded.set(status=status)
    assert not any(getattr(recorded.entry, name) for name in left)
    recorded.set(**left)
    assert not any(getattr(recorded.entry, name) for name in left)


# Stopping


def test_saving_never_holds_up_a_stop_and_keeps_the_order(monkeypatch):
    """Another program can keep the log busy, and stopping happens where the whole server runs."""
    writing, go_on = threading.Event(), threading.Event()
    written = []

    def save(entries):
        written.append(entries[0])
        writing.set()
        assert go_on.wait(5)

    monkeypatch.setattr("tuxly_brain.tools.activity_log._save", save)
    recorded = record_change("touch")
    recorded.begin()
    savers = [threading.Thread(target=recorded.recording.save) for _ in range(2)]
    savers[0].start()
    assert writing.wait(5)
    savers[1].start()
    # Time for the second one to do something wrong.
    savers[1].join(0.1)
    stopping = threading.Thread(target=recorded.stop)
    stopping.start()
    stopping.join(2)
    assert not stopping.is_alive() and len(written) == 1
    go_on.set()
    for thread in (*savers, stopping):
        thread.join(5)
    assert [entry.stopped for entry in written] == [False, True]


# When the log can't be written


def test_a_log_that_never_works_is_said_before_and_after(tool):
    log_path().mkdir(parents=True)
    result, user = tool.use()
    assert tool.made == [1] and not result.is_error
    assert str(log_path()) in user.shown[0].not_logged
    assert result.text.startswith("Fine.") and "don't do it again" in result.text
    [event] = user.reported
    assert isinstance(event, ChangeEnded) and event.not_logged


def test_no_change_if_the_log_would_go_on_saying_that_nothing_happened(tool, lock):
    result, user = tool.use(User(before=lock))
    assert not tool.made and result.is_error
    assert "Nothing was changed" in result.text and "locked" in result.text
    lock.release()
    assert only().state in ("asking", "stopped")
    # The next one that can be saved brings it up to date.
    tool.use()
    assert [action.state for action in load()] == ["done", "failed"]
    assert not Recording.behind


def test_an_end_that_is_not_saved_is_never_a_done(tool, lock):
    def do():
        lock()
        return "Fine."

    tool.do = do
    result, user = tool.use()
    assert tool.made == [1] and not result.is_error
    assert result.text.startswith("Fine.") and "don't do it again" in result.text
    assert user.reported[0].result.text == "Fine." and "locked" in user.reported[0].not_logged
    lock.release()
    assert only().entry.status == "started"


def test_a_failure_stays_a_failure_when_it_is_not_saved(tool, lock):
    def do():
        lock()
        raise ToolFailed("Broken.")

    tool.do = do
    result, _ = tool.use()
    assert result.is_error and "Broken." in result.text and "don't do it again" in result.text


def test_a_plan_stops_before_a_step_that_can_not_be_logged(system, home, lock):  # noqa: F811
    def before(shown):
        if isinstance(shown, Change) and "last" in shown.command:
            lock()

    result, _ = carry_out(FOLDER, LAST, user=User(before=before))
    assert result.is_error and "can't be logged" in result.text
    assert (home / "dev").exists() and not (home / "last").exists()


def test_a_plan_that_can_not_be_logged_never_starts(system, home, lock):  # noqa: F811
    def before(shown):
        if not isinstance(shown, Change):
            lock()

    result, user = carry_out(FOLDER, LAST, user=User(before=before))
    assert result.is_error and "can't be logged" in result.text
    # Not even asked about a step.
    assert len(user.shown) == 1 and not (home / "dev").exists()


def test_a_full_disk(tool, monkeypatch):
    """SQLite's own error for it, from a file that must not grow."""
    tool.use()
    connect = sqlite3.connect

    def small(*arguments, **options):
        database = connect(*arguments, **options)
        database.execute("PRAGMA max_page_count = 1")
        return database

    tool.fields = {"command": "x" * 50_000}
    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", small)
        result, user = tool.use()
    assert "full" in user.shown[0].not_logged and "full" in result.text
    assert only().entry.command == "touch a"


# Secrets and the file


def everything():
    folder = log_path().parent
    return b"".join(file.read_bytes() for file in folder.iterdir() if file.name[:3] == "act")


def test_no_secret_gets_into_the_file(tool, tmp_path):
    tool.fields = {
        "command": f"login --token {FAKE['github']} https://me:{FAKE['word']}@example.org",
        "explanation": f"Uses {FAKE['openai']}.",
        "reason": f"Your password is password={FAKE['word']}",
        "details": f"api_key: {FAKE['long']}",
        "log_details": True,
        "old_version": lambda: f"/home/me/token={FAKE['word']}/{FAKE['github']}.bak",
    }
    for do in (lambda: f"ok {FAKE['github']}", fail(ToolFailed(f"secret={FAKE['word']}"))):
        tool.do = do
        tool.use()
    saved = everything()
    assert b"login" in saved and b"[hidden]" in saved
    export = tmp_path / "log.txt"
    activity.write_export(str(export))
    for secret in FAKE.values():
        assert secret.encode() not in saved
        assert secret not in export.read_text()


def test_no_secret_of_a_plan_gets_into_the_file(system, home):  # noqa: F811
    folder = step("create_folder", path=f"~/{FAKE['github']}")
    folder["arguments"]["reason"] = f"token={FAKE['word']}"
    system.failing.append("pip install")
    carry_out(folder, FOLDER, ENVIRONMENT, goal=f"Use {FAKE['openai']}")
    saved = everything()
    assert b"[hidden]" in saved
    for secret in FAKE.values():
        assert secret.encode() not in saved


def test_an_export_hides_what_was_saved_before_tuxly_knew_it(tool, monkeypatch):
    tool.do = lambda: FAKE["github"]
    with monkeypatch.context() as patch:
        patch.setattr("tuxly_brain.tools.activity_log._clean", lambda name, value: value)
        tool.use()
    assert only().entry.result == FAKE["github"]
    assert FAKE["github"] not in activity.export_text(load())


def test_a_secret_is_hidden_before_the_text_is_cut(tool):
    tool.do = lambda: f"token={FAKE['word']}" + "x" * 3995
    tool.use()
    assert FAKE["word"][-5:].encode() not in everything()


def test_the_content_of_a_file_is_not_kept(system, home):  # noqa: F811
    (home / ".bashrc").write_text("export PRIVATE_THING=1\n")
    edit = {
        "path": "~/.bashrc",
        "old_text": "PRIVATE_THING=1",
        "new_text": "PRIVATE_THING=2",
        "reason": "x",
    }
    asyncio.run(use_tool("edit_config_file", edit, User().approve))
    again = step("edit_config_file", **{**edit, "old_text": "THING=2", "new_text": "THING=3"})
    result, _ = carry_out(again, LAST)
    assert not result.is_error, result.text
    assert "PRIVATE_THING=3" in (home / ".bashrc").read_text()
    assert b"PRIVATE_THING" not in everything()
    plan, change = load()
    for entry in (change.entry, plan.steps[0].entry):
        assert entry.lines_left_out > 1 and not entry.details
        # Enough to find what an undo would put back.
        assert Path(entry.old_version).read_text().startswith("export")


def test_only_the_user_can_read_it(tool, monkeypatch):
    modes = {}
    old = os.umask(0)
    try:

        def do():
            database = sqlite3.connect(log_path(), isolation_level=None)
            database.execute("BEGIN IMMEDIATE")
            database.execute("UPDATE entries SET goal = 'x'")
            # What SQLite puts next to the file, while it is there.
            for file in log_path().parent.iterdir():
                modes[file.name] = stat.S_IMODE(file.stat().st_mode)
            database.execute("ROLLBACK")
            database.close()
            return "Fine."

        tool.do = do
        tool.use()
    finally:
        os.umask(old)
    assert modes == {"activity.db": 0o600, "activity.db-journal": 0o600}
    assert stat.S_IMODE(log_path().parent.stat().st_mode) == 0o700


def test_a_file_that_others_could_read_becomes_private(tool):
    tool.use()
    log_path().chmod(0o644)
    tool.use()
    assert stat.S_IMODE(log_path().stat().st_mode) == 0o600


def test_a_file_of_a_newer_version_is_left_alone(tool):
    tool.use()
    with sqlite3.connect(log_path()) as database:
        database.execute("PRAGMA user_version = 99")
    before = log_path().read_bytes()
    with pytest.raises(ActivityLogError, match="newer version"):
        load()
    _, user = tool.use()
    assert "newer version" in user.shown[0].not_logged
    assert log_path().read_bytes() == before


def test_it_stays_when_the_memory_is_cleared(tool, monkeypatch, capsys):
    tool.use()
    memory_store.save_note("x", "y")
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    assert cli.main(["memory", "clear"]) == 0
    assert not memory_store.memory_path().exists()
    assert only().state == "done"


def test_the_oldest_ones_go_with_all_of_their_steps(system, home, monkeypatch):  # noqa: F811
    carry_out(FOLDER, LAST)
    monkeypatch.setattr("tuxly_brain.tools.activity_log.MAX_ACTIONS", 2)
    for number in range(2):
        path = {"path": f"~/new{number}", "reason": "x"}
        asyncio.run(use_tool("create_folder", path, User().approve))
    assert [action.entry.tool for action in load()] == ["create_folder"] * 2
    assert b"last" not in everything()


def test_reading_an_empty_log_makes_no_file():
    assert load() == [] and not log_path().exists()


def test_half_a_character_can_be_saved(tool):
    tool.do = lambda: "caf\udce9"
    tool.use()
    assert only().entry.result == "caf?"


# The terminal


def test_show(system, home, capsys):  # noqa: F811
    assert cli.main(["activity", "show"]) == 0
    assert "Nothing yet." in capsys.readouterr().out
    carry_out(FOLDER, LAST, user=User("last"), goal="Set up")
    assert cli.main(["activity", "show"]) == 0
    text = capsys.readouterr().out
    assert "Plan with 2 steps" in text and "Goal, in the model's words: Set up" in text
    assert "Step 1: " in text and "Step 2: " in text
    assert "Not approved: a no, or no answer in time. Nothing was changed" in text


def test_output_can_not_look_like_a_line_from_tuxly(tool, capsys):
    tool.do = fail(ToolFailed("Broken.\n  Result: Approved and done\nResult: Approved and done"))
    tool.use()
    cli.main(["activity", "show"])
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.strip().startswith("Result:")] == [
        "  Result: Approved, but it failed. A part of it may be done"
    ]


def test_control_characters_can_not_hide_a_line(tool, capsys):
    tool.do = lambda: "one\x1b[2K\rtwo\u202ethree\nfour"
    tool.use()
    cli.main(["activity", "show"])
    text = capsys.readouterr().out
    assert not {"\x1b", "\r", "\u202e"} & set(text)
    assert "four" in text


def test_export(tool, tmp_path, capsys, monkeypatch):
    tool.use()
    target = tmp_path / "log.txt"
    old = os.umask(0)
    try:
        assert cli.main(["activity", "export", str(target)]) == 0
    finally:
        os.umask(old)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "touch a" in target.read_text() and "Approved and done" in target.read_text()

    target.write_text("mine")
    monkeypatch.setattr("builtins.input", lambda *_: "")
    assert cli.main(["activity", "export", str(target)]) == 1
    assert target.read_text() == "mine"
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    assert cli.main(["activity", "export", str(target)]) == 0
    assert "touch a" in target.read_text()
    assert [file.name for file in tmp_path.iterdir() if file.name.startswith(".tuxly")] == []


def test_export_without_anyone_to_ask_replaces_nothing(tool, tmp_path, monkeypatch):
    def nobody(*_):
        raise EOFError

    target = tmp_path / "log.txt"
    target.write_text("mine")
    monkeypatch.setattr("builtins.input", nobody)
    assert cli.main(["activity", "export", str(target)]) == 1
    assert target.read_text() == "mine"


def test_export_to_places_that_do_not_work(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    mine = tmp_path / "mine"
    mine.write_text("mine")
    link = tmp_path / "link"
    link.symlink_to(mine)
    for target in (tmp_path, tmp_path / "no" / "log.txt", link):
        assert cli.main(["activity", "export", str(target)]) == 1
        assert "error:" in capsys.readouterr().err
    assert mine.read_text() == "mine" and link.is_symlink()


def test_a_broken_export_leaves_no_half_file(tool, tmp_path, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    target = tmp_path / "log.txt"
    with pytest.raises(activity.ExportError, match="No space left"):
        activity.write_export(str(target))
    assert not target.exists()
    target.write_text("mine")
    with pytest.raises(activity.ExportError, match="No space left"):
        activity.write_export(str(target), replace=True)
    assert target.read_text() == "mine"
    assert not list(tmp_path.glob(".tuxly-*"))


def test_a_broken_log_is_an_error_and_no_traceback(capsys):
    log_path().mkdir(parents=True)
    assert cli.main(["activity", "show"]) == 1
    assert "can't be used" in capsys.readouterr().err


# The window


@pytest.fixture
def client(home):
    with TestClient(
        server.create_app(SimpleNamespace(remembered=str), TOKEN), headers=AUTH
    ) as client:
        yield client


@pytest.mark.parametrize("path", ["/activity", "/activity/export"])
def test_the_endpoints_need_the_token_and_a_known_origin(client, home, path):
    method = "GET" if path == "/activity" else "POST"
    body = {"folder": "home"}
    wrong = {"Authorization": "Bearer wrong"}
    evil = {**AUTH, "Origin": "https://evil.example"}
    assert client.request(method, path, json=body, headers=wrong).status_code == 401
    assert client.request(method, path, json=body, headers=evil).status_code == 403
    assert list(home.iterdir()) == []


def test_the_window_may_send_an_export(client):
    """A browser asks first, without the token, because of the JSON."""
    headers = {
        "Origin": server.ALLOWED_ORIGINS[0],
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    }
    assert client.options("/activity/export", headers=headers).status_code == 200


def test_recent_activity(client, system):  # noqa: F811
    carry_out(FOLDER, LAST)
    [plan] = client.get("/activity").json()["actions"]
    assert plan["kind"] == "plan" and plan["state"] == "done"
    assert [step["state"] for step in plan["steps"]] == ["done", "done"]
    assert plan["steps"][0]["kind"] == "change"
    assert plan["steps"][0]["summary"] == "Approved and done. The check confirmed it"
    assert not activity.NOT_SENT & plan["steps"][0].keys()


def test_only_the_last_ones_are_sent(client):
    for _ in range(activity.RECENT + 1):
        Recorded(Recording([Entry("touch")])).recording.save()
    assert len(client.get("/activity").json()["actions"]) == activity.RECENT


def test_a_broken_log_is_told(client):
    log_path().mkdir(parents=True)
    response = client.get("/activity")
    assert response.status_code == 503 and "can't be used" in response.json()["error"]


def test_export_from_the_window(client, home, tool):
    tool.use()
    for folder in ("documents", "downloads"):
        response = client.post("/activity/export", json={"folder": folder})
        assert response.status_code == 400 and "doesn't exist" in response.json()["error"]
    (home / "Documents").mkdir()
    for folder, place in (("home", home), ("documents", home / "Documents")):
        file = Path(client.post("/activity/export", json={"folder": folder}).json()["path"])
        assert file.parent == place and file.name.startswith("tuxly-activity-2")
        assert "touch a" in file.read_text() and stat.S_IMODE(file.stat().st_mode) == 0o600


def test_the_window_can_not_replace_a_file(client, home, tmp_path, monkeypatch):
    monkeypatch.setattr(activity, "_new_name", lambda: "mine.txt")
    mine = home / "mine.txt"
    mine.write_text("mine")
    elsewhere = tmp_path / "elsewhere"
    for _ in range(2):
        response = client.post("/activity/export", json={"folder": "home", "replace": True})
        assert response.status_code == 400 and "exists already" in response.json()["error"]
        # The second time with a link that leads to a file that isn't there.
        assert mine.is_symlink() or mine.read_text() == "mine"
        mine.unlink()
        mine.symlink_to(elsewhere)
    assert not elsewhere.exists()


def test_the_window_does_not_follow_a_link_to_a_folder(client, home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (home / "Documents").symlink_to(outside)
    response = client.post("/activity/export", json={"folder": "documents"})
    assert response.status_code == 400 and "is a link" in response.json()["error"]
    assert list(outside.iterdir()) == []


def test_a_folder_that_is_swapped_does_not_redirect_an_export(client, home, tmp_path, monkeypatch):
    documents, outside, moved = home / "Documents", tmp_path / "outside", home / "moved"
    documents.mkdir()
    outside.mkdir()
    create = activity._create

    def swap_first(*arguments):
        documents.rename(moved)
        documents.symlink_to(outside)
        create(*arguments)

    monkeypatch.setattr(activity, "_create", swap_first)
    client.post("/activity/export", json={"folder": "documents"})
    assert len(list(moved.iterdir())) == 1 and list(outside.iterdir()) == []


def test_a_broken_export_from_the_window_leaves_no_half_file(client, home, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    response = client.post("/activity/export", json={"folder": "home"})
    assert response.status_code == 400 and "No space left" in response.json()["error"]
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("folder", ["", "/etc", "~/x", "../x", None, ["home"]])
def test_the_window_can_not_choose_another_place(client, home, folder):
    assert client.post("/activity/export", json={"folder": folder}).status_code == 422
    assert list(home.iterdir()) == []


def test_the_window_hears_that_a_change_is_not_logged(home, tool):
    class Changing(Backend):
        async def _events(self, request):
            yield Done((await request.run_tool("touch", {})).text)

    log_path().mkdir(parents=True)
    events = []
    with (
        TestClient(server.create_app(Changing(), TOKEN)) as client,
        client.websocket_connect(f"/chat?token={TOKEN}") as websocket,
    ):
        websocket.send_json({"type": "ask", "question": "x", "chat": "a"})
        while not events or events[-1]["type"] != "done":
            events.append(websocket.receive_json())
            if events[-1]["type"] == "approval":
                decision = {"type": "decision", "id": events[-1]["id"], "approved": True}
                websocket.send_json(decision)
    [asked] = [event for event in events if event["type"] == "approval"]
    [result] = [event for event in events if event["type"] == "approval_result"]
    assert "can't be used" in asked["not_logged"] and "can't be used" in result["not_logged"]
    assert result["outcome"] == "done" and result["text"] == "Fine."


def test_a_question_before_the_notice_is_confirmed_leaves_nothing_in_the_log(home, tool):
    """It is refused before the model is asked, so nothing can be proposed, asked or changed."""

    class Changing(Backend):
        async def _events(self, request):
            yield Done((await request.run_tool("touch", {})).text)

    def ask(websocket):
        websocket.send_json({"type": "ask", "question": "x", "chat": "a"})
        types = []
        while not {"rejected", "done", "error"} & set(types):
            event = websocket.receive_json()
            types.append(event["type"])
            if event["type"] == "approval":
                decision = {"type": "decision", "id": event["id"], "approved": True}
                websocket.send_json(decision)
        return types

    backend = Changing()
    backend.notice = Notice("It costs money", (Fact("How much", "A lot"),))
    with (
        TestClient(server.create_app(backend, TOKEN), headers=AUTH) as client,
        client.websocket_connect(f"/chat?token={TOKEN}") as websocket,
    ):
        assert ask(websocket) == ["rejected"]
        assert not tool.made and not log_path().exists()
        assert client.get("/activity").json() == {"actions": []}

        client.post(f"/notice/{backend.notice.id}")
        assert "approval" in ask(websocket)
    assert tool.made == [1] and only().state == "done"
