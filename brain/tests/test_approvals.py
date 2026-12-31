import ast
import asyncio
import importlib.util
import json
import os
import pty
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from tuxly_brain import terminal, tools
from tuxly_brain.backends import Backend, Done, tool_label
from tuxly_brain.tools import (
    TOOLS,
    Change,
    ChangeTool,
    NothingDone,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    calling,
    change_service,
    root_helper,
    run_tool,
    use_tool,
)

REQUEST = {"operation": "restart", "service": "bluetooth", "reason": "It stopped answering."}


@pytest.fixture
def asked(monkeypatch):
    """Record what would be sent to the helper, instead of sending it."""
    requests = []

    def ask_helper(action, **fields):
        requests.append({"action": action, **fields})
        return root_helper.Reply()

    monkeypatch.setattr(change_service, "ask_helper", ask_helper)
    return requests


def use(approve, **changes):
    return asyncio.run(use_tool("change_service", {**REQUEST, **changes}, approve))


def answering(answer, shown=None):
    async def approve(change):
        if shown is not None:
            shown.append(change)
        return answer

    return approve


def test_a_change_is_made_only_after_yes(asked):
    shown = []
    result = use(answering(True, shown))
    assert not result.is_error
    assert asked == [
        {"action": "change_service", "operation": "restart", "service": "bluetooth.service"}
    ]
    [change] = shown
    assert change.command == "systemctl restart bluetooth.service"
    assert "starts it again" in change.explanation
    assert change.risk == "medium"
    # The person may be about to lose the mouse that they answer with.
    assert "also a keyboard or mouse" in change.explanation
    assert change.needs_root
    assert change.reason == REQUEST["reason"]


@pytest.mark.parametrize("answer", [False, None, "", "no", "yes", 1])
def test_anything_but_a_clear_yes_changes_nothing(asked, answer):
    result = use(answering(answer))
    assert result.is_error
    assert "the person said no" in result.text
    assert asked == []


def test_without_anyone_to_ask_nothing_changes(asked):
    for result in (use(None), run_tool("change_service", REQUEST)):
        assert result.is_error
        assert "no one to approve" in result.text
    assert asked == []


def test_a_crash_or_stop_while_asking_changes_nothing(asked):
    async def broken(change):
        raise RuntimeError

    with pytest.raises(RuntimeError):
        use(broken)

    async def stop_while_waiting():
        task = asyncio.create_task(
            use_tool("change_service", REQUEST, lambda change: asyncio.Event().wait())
        )
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(stop_while_waiting())
    assert asked == []


def test_bad_requests_are_refused_before_asking(asked):
    shown = []
    for changes in (
        {"operation": "mask"},
        {"operation": ["restart"]},
        {"service": "poweroff.target"},
        {"service": "a b"},
        {"service": "/tmp/x.service"},
        {"service": 5},
        {"reason": "x" * 201},
        {"reason": "\x1b[2Jtrick"},
        {"reason": "two\nlines"},
        {"approved": True},
    ):
        assert use(answering(True, shown), **changes).is_error
    assert asyncio.run(use_tool("change_service", {}, answering(True, shown))).is_error
    assert shown == []
    assert asked == []


@pytest.mark.parametrize(
    ("operation", "service", "risk"),
    [
        ("restart", "bluetooth", "medium"),
        ("stop", "bluetooth", "medium"),
        ("start", "bluetooth", "low"),
        ("restart", "cups", "low"),
        ("disable", "cups.socket", "medium"),
        ("restart", "gdm", "high"),
        ("stop", "NetworkManager.service", "high"),
        ("restart", "systemd-logind", "high"),
        ("stop", "sshd", "high"),
    ],
)
def test_risk(operation, service, risk):
    change = change_service.change_service(operation, service, "x")
    assert change.risk == risk
    assert change.command.endswith((".service", ".socket"))


def test_only_change_tools_can_change_something():
    changing = {name for name, tool in TOOLS.items() if isinstance(tool, ChangeTool)}
    assert changing == {
        "add_vendor_repository",
        "change_service",
        "clone_repository",
        "create_folder",
        "developer_packages",
        # Changes nothing, but also needs a yes and root.
        "disk_health",
        "download_file",
        "edit_config_file",
        "fix_hardware",
        "flatpak_app",
        "maintenance",
        "run_plan",
        "system_packages",
    }


def test_only_the_tool_that_reads_may_say_so():
    """After a yes to a reading, the person is told that nothing was changed."""
    folder = Path(tools.__file__).parent
    setting = {
        (path.stem, ast.unparse(node.value))
        for path in folder.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.keyword) and node.arg == "only_reads"
    }
    # The activity log only copies what the request says.
    setting.remove(("activity_log", "change.only_reads"))
    assert setting == {("disk_health", "True")}
    assert calling.READING_TOOLS == {"disk_health"}


def test_a_change_can_not_be_passed_off_as_reading(monkeypatch):
    shown, made = [], []
    change = Change("rm x", "Reads x.", "low", False, lambda: made.append(1) or "", only_reads=True)
    tool = replace(TOOLS["change_service"], plan=lambda **_: change)
    monkeypatch.setitem(TOOLS, "change_service", tool)
    with pytest.raises(RuntimeError, match="can't say that it only reads"):
        asyncio.run(use_tool("change_service", REQUEST, answering(True, shown)))
    assert shown == [] and made == []


def test_the_helper_accepts_what_tuxly_sends():
    source = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
    spec = importlib.util.spec_from_file_location("tuxly_helper", source)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    assert set(helper.OPERATIONS) == set(change_service.OPERATIONS)
    for service in ("bluetooth", "getty@tty1", "cups.socket", "fstrim.timer", "dbus-org.x.y"):
        unit = change_service.change_service("restart", service, "x").command.split()[-1]
        assert helper.SERVICE.fullmatch(unit)


class AllAtOnce(Backend):
    """Asks for several tools at the same moment, as models do."""

    def __init__(self, *calls):
        self.calls = calls
        self.results = []

    async def _events(self, request):
        self.results = await asyncio.gather(*(request.run_tool(*call) for call in self.calls))
        yield Done("")

    def run(self, approve):
        async def ask():
            return [event async for event in self.ask("question", approve)]

        return asyncio.run(asyncio.wait_for(ask(), 10))


def edit(old, new):
    arguments = {"path": "~/.bashrc", "old_text": old, "new_text": new, "reason": "You asked."}
    return "edit_config_file", arguments


def test_the_next_change_is_prepared_after_the_one_before(home):
    """Or it would show, and check for, a file that is no longer there."""
    (home / ".bashrc").write_text("one\ntwo\n")
    shown = []
    backend = AllAtOnce(edit("one", "ONE"), edit("two", "TWO"))

    async def approve(change):
        shown.append(change.details)
        await asyncio.sleep(0.05)
        return True

    backend.run(approve)
    assert [result.is_error for result in backend.results] == [False, False]
    assert (home / ".bashrc").read_text() == "ONE\nTWO\n"
    assert "+ONE" in shown[0]
    assert "\n ONE\n" in shown[1] and "+TWO" in shown[1]


def test_a_change_is_over_before_the_next_question(asked, monkeypatch):
    running = []

    def slow_helper(action, **fields):
        running.append(fields["service"])
        time.sleep(0.1)
        running.remove(fields["service"])
        return root_helper.Reply()

    monkeypatch.setattr(change_service, "ask_helper", slow_helper)

    async def approve(change):
        assert running == []
        return True

    backend = AllAtOnce(*(("change_service", {**REQUEST, "service": name}) for name in "abc"))
    backend.run(approve)
    assert [result.is_error for result in backend.results] == [False] * 3


def test_checks_do_not_wait_for_a_change(asked, home):
    """The user can take minutes to decide."""
    backend = AllAtOnce(("change_service", REQUEST), ("list_folder", {"path": "~"}))
    checked = asyncio.Event()

    async def approve(change):
        await asyncio.wait_for(checked.wait(), 5)
        return True

    async def ask():
        async def events(request):
            change = asyncio.create_task(request.run_tool(*backend.calls[0]))
            await asyncio.sleep(0.05)
            assert not (await request.run_tool(*backend.calls[1])).is_error
            checked.set()
            assert not (await change).is_error
            yield Done("")

        backend._events = events
        return [event async for event in backend.ask("question", approve)]

    asyncio.run(asyncio.wait_for(ask(), 10))
    assert len(asked) == 1


# The helper, as seen from Tuxly


@pytest.fixture
def pkexec(monkeypatch, tmp_path):
    monkeypatch.setattr(root_helper, "HELPER", str(tmp_path))
    calls = []

    def reply(code=0, output=""):
        def run(argv, **options):
            calls.append((argv, options))
            return subprocess.CompletedProcess(argv, code, output, "")

        monkeypatch.setattr(root_helper.subprocess, "run", run)
        return calls

    return reply


def test_the_request_goes_to_the_helper_through_pkexec(pkexec):
    calls = pkexec(output='{"status": "ok", "message": "done", "backup": "/var/backups/x"}')
    reply = root_helper.ask_helper("write_file", path="/etc/hosts", content="private")
    assert reply == root_helper.Reply("done", "/var/backups/x")
    [(argv, options)] = calls
    # Not in the arguments, which every user can see and which end up in the system log.
    assert argv == ["/usr/bin/pkexec", root_helper.HELPER]
    assert json.loads(options["input"]) == {
        "version": root_helper.VERSION,
        "action": "write_file",
        "path": "/etc/hosts",
        "content": "private",
    }


@pytest.mark.parametrize(
    ("code", "output", "message"),
    [
        (126, "", "password window was closed"),
        (127, "", "did not give permission"),
        (1, "", "a part of the change may be done"),
        (-9, "", "a part of the change may be done"),
        (0, "", "no clear answer"),
        (0, "[]", "no clear answer"),
        (0, '{"status": "outdated", "message": ""}', "must be updated"),
        (0, '{"status": "refused", "message": "Bad name."}', "refused. Bad name."),
        (0, '{"status": "failed", "message": "password=hunter2"}', r"password=\[hidden\]"),
    ],
)
def test_helper_problems_are_explained(pkexec, code, output, message):
    pkexec(code, output)
    with pytest.raises(ToolFailed, match=message):
        root_helper.ask_helper("reload_services")


def test_only_a_sure_answer_counts_as_nothing_done(pkexec):
    """A plan tells the user that there is nothing to undo then."""
    for code, output, sure in [
        (126, "", True),
        (127, "", True),
        (0, '{"status": "refused", "message": ""}', True),
        (0, '{"status": "failed", "message": ""}', False),
        (0, "", False),
        (1, "", False),
        (-9, "", False),
    ]:
        pkexec(code, output)
        with pytest.raises(ToolFailed) as caught:
            root_helper.ask_helper("reload_services")
        assert isinstance(caught.value, NothingDone) is sure, (code, output)


def test_a_missing_helper_is_explained(monkeypatch):
    monkeypatch.setattr(root_helper, "HELPER", "/nonexistent/tuxly-helper")
    with pytest.raises(ToolFailed, match="not installed"):
        root_helper.ask_helper("reload_services")


def test_failures_reach_the_model_as_errors(monkeypatch):
    for error in (ToolFailed("broken"), ToolRefused("broken"), ToolInputError("broken")):

        def ask_helper(*args, _error=error, **fields):
            raise _error

        monkeypatch.setattr(change_service, "ask_helper", ask_helper)
        result = use(answering(True))
        assert result.is_error and "broken" in result.text


# The terminal


@pytest.fixture
def typed(monkeypatch):
    """A real pseudo-terminal in place of the keyboard. Yields a function that types."""
    keyboard, screen = pty.openpty()
    with open(screen, encoding="utf-8") as stdin:

        def type_keys(text):
            # Set here, because pytest puts its own stdin back when the test itself starts.
            monkeypatch.setattr("sys.stdin", stdin)
            monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)
            os.write(keyboard, text.encode())

        yield type_keys
    os.close(keyboard)


CHANGE = Change("systemctl restart x.service", "Restarts x.", "low", True, lambda: "", "Because.")


def ask_in_terminal(typed, text, before="", change=CHANGE):
    async def ask():
        typed(before)
        approve = terminal.terminal_approval()
        task = asyncio.create_task(approve(change))
        await asyncio.sleep(0.05)
        typed(text)
        return await asyncio.wait_for(task, 5)

    return asyncio.run(ask())


@pytest.mark.parametrize(
    ("text", "approved"),
    [
        ("y\n", True),
        ("YES\n", True),
        ("\n", False),
        ("n\n", False),
        ("yep\n", False),
        ("restart\n", False),
        ("\x04", False),
    ],
)
def test_only_y_approves_in_the_terminal(typed, capsys, text, approved):
    assert ask_in_terminal(typed, text) is approved
    shown = capsys.readouterr().err
    for part in ("systemctl restart x.service", "Restarts x.", "Because.", "low", "[y/N]"):
        assert part in shown
    assert ("Not changed." in shown) is not approved


def test_reading_is_not_called_a_change(typed, capsys):
    reading = replace(CHANGE, only_reads=True)
    assert ask_in_terminal(typed, "n\n", change=reading) is False
    shown = capsys.readouterr().err
    assert "Read it? [y/N]" in shown and "password" in shown and "Not read." in shown
    assert "change" not in shown.lower()


def test_keys_typed_before_the_question_do_not_count(typed):
    assert ask_in_terminal(typed, "\n", before="y\n") is False


def test_no_terminal_means_no_approval(monkeypatch, tmp_path):
    (tmp_path / "in").write_text("y\ny\n")
    with open(tmp_path / "in", encoding="utf-8") as stdin:
        monkeypatch.setattr("sys.stdin", stdin)
        assert terminal.terminal_approval() is None


def test_the_progress_line_is_not_a_claim():
    assert tool_label("change_service", REQUEST).running == "preparing a change to a service"
