import os

import pytest

from tuxly_brain import cli, server
from tuxly_brain.backends import (
    Backend,
    BackendError,
    Done,
    Notice,
    TextChunk,
    ToolEnded,
    ToolStarted,
    agent_sdk,
    claude_api,
    ollama,
)
from tuxly_brain.settings import save_setting


class FakeBackend(Backend):
    async def _events(self, request):
        question = request.prompt
        label = "checking network status"
        yield TextChunk("Let me look.")
        yield ToolStarted("1", "network_status", label)
        yield ToolEnded("1", "network_status", label, duration_ms=5, is_error=False)
        if question == "fail":
            raise BackendError("no connection")
        yield TextChunk("You asked: ")
        yield TextChunk(question)
        yield Done(f"You asked: {question}")


@pytest.fixture(autouse=True)
def fake_backend(monkeypatch):
    monkeypatch.setattr(agent_sdk, "AgentSdkBackend", FakeBackend)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TUXLY_OFFLINE", raising=False)


def test_parses_the_question():
    args = cli.build_parser().parse_args(["ask", " why is my wifi not working? "])
    assert args.command == "ask"
    assert args.question == "why is my wifi not working?"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["ask"],
        ["ask", "  "],
        ["fix", "wifi"],
        ["serve", "--port", "x"],
        ["serve", "--port", "70000"],
    ],
)
def test_rejects_bad_arguments(argv):
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2


def test_answer_goes_to_stdout_and_progress_to_stderr(capsys):
    assert cli.main(["ask", "hello"]) == 0
    output = capsys.readouterr()
    # Exact, so that streaming can't change what the terminal shows.
    assert output.out == "\nYou asked: hello\n"
    assert output.err == "→ checking network status\n"


def test_the_terminal_uses_the_saved_mode(monkeypatch, capsys, memory_folder):
    prompts = []

    class Listening(FakeBackend):
        async def _events(self, request):
            prompts.append(request.system_prompt)
            yield Done("")

    monkeypatch.setattr(agent_sdk, "AgentSdkBackend", Listening)
    cli.main(["ask", "a"])
    save_setting("mode", "expert")
    cli.main(["ask", "b"])
    assert "may be new to Linux" in prompts[0] and "knows Linux well" in prompts[1]
    capsys.readouterr()
    (memory_folder / "memory.db").write_text("not a database " * 100)
    offline = type("Offline", (Listening,), {"model": "small"})
    monkeypatch.setattr(ollama, "OllamaBackend", offline)
    assert cli.main(["ask", "c"]) == 0
    assert "may be new to Linux" in prompts[2]
    errors = capsys.readouterr().err
    assert "warning: using the beginner mode." in errors
    assert "can't read whether it may go online, so it stays offline" in errors


def test_backend_error_sets_the_exit_code(capsys):
    assert cli.main(["ask", "fail"]) == 1
    assert "error: no connection" in capsys.readouterr().err


class KeyBackend(FakeBackend):
    def __init__(self, key):
        KeyBackend.key = key


@pytest.mark.parametrize("place", ["environment", "file"])
def test_an_api_key_is_used_and_the_cost_is_said_before_anything_is_sent(
    capsys, monkeypatch, no_real_key, place
):
    seen = []

    class Watching(KeyBackend):
        async def _events(self, request):
            seen.append(capsys.readouterr().err)
            yield Done("ok")

    monkeypatch.setattr(claude_api, "ClaudeApiBackend", Watching)
    if place == "environment":
        monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    else:
        no_real_key.write_text("ANTHROPIC_API_KEY=made-up\n")
        no_real_key.chmod(0o600)
    assert cli.main(["ask", "hello"]) == 0
    assert KeyBackend.key == "made-up"
    assert seen == [f"{cli.CHARGE_WARNING}\n"]
    for part in ("charged to your API account", "notes about earlier problems", "a project"):
        assert part in seen[0]
    assert "made-up" not in seen[0]


def test_a_warning_about_the_env_file_is_shown(capsys, monkeypatch, no_real_key):
    monkeypatch.setattr(claude_api, "ClaudeApiBackend", KeyBackend)
    no_real_key.write_text("ANTHROPIC_API_KEY=made-up\n")
    no_real_key.chmod(0o644)
    assert cli.main(["ask", "hello"]) == 0
    assert "Warning: The permissions of" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["offline", "key", "login"])
def test_no_command_gets_a_key_whatever_model_answers(monkeypatch, commands, mode):
    # Put together here, so that no scanner takes it for a real one.
    secret = "-".join(["made", "up", "0123456789abcdef"])
    used = []

    class Checking(FakeBackend):
        model = "small"

        def __init__(self, key=""):
            pass

        async def _events(self, request):
            used.append(type(self).__name__)
            await request.run_tool("services", {})
            yield Done("ok")

    for module, name in (
        (ollama, "OllamaBackend"),
        (claude_api, "ClaudeApiBackend"),
        (agent_sdk, "AgentSdkBackend"),
    ):
        monkeypatch.setattr(module, name, type(name, (Checking,), {}))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", secret)
    if mode != "login":
        monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    monkeypatch.setenv("TUXLY_OFFLINE", str(int(mode == "offline")))

    assert cli.main(["ask", "hello"]) == 0
    expected = {"offline": "OllamaBackend", "key": "ClaudeApiBackend", "login": "AgentSdkBackend"}
    assert used == [expected[mode]]
    assert commands.calls
    for _, options in commands.calls:
        assert secret not in options["env"].values()
    assert "ANTHROPIC_API_KEY" not in os.environ
    # The login can come from here, so its backend still needs it.
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == secret


def test_without_a_key_the_login_is_used_and_nothing_is_said(capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "  ")
    monkeypatch.setattr(claude_api, "ClaudeApiBackend", None)
    assert cli.main(["ask", "hello"]) == 0
    assert "API" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, open_", [(["ask", "q"], False), (["chat"], False), (["serve"], True)]
)
def test_only_the_window_still_has_to_confirm_the_cost(chosen, monkeypatch, argv, open_):
    class Costly(FakeBackend):
        def __init__(self, key):
            self.notice = Notice("It costs money", ())
            backends.append(self)

    backends = []
    monkeypatch.setattr(claude_api, "ClaudeApiBackend", Costly)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    assert cli.main(argv) == 0
    assert (backends[0].notice is not None) == open_


# Online or offline


class OfflineBackend(FakeBackend):
    model = "small"


@pytest.fixture
def chosen(monkeypatch):
    """The model that each command would use. No command gets any further than that."""
    seen = []

    def used(backend):
        seen.append("offline" if backend._stays_offline() else type(backend.online))

    monkeypatch.setattr(ollama, "OllamaBackend", OfflineBackend)

    async def ask(backend, question, conversation=None):
        used(backend)
        return 0

    def start(backend, *_):
        used(backend)
        return 0

    monkeypatch.setattr(cli, "ask", ask)
    monkeypatch.setattr(cli, "chat", start)
    monkeypatch.setattr(server, "serve", start)
    return seen


COMMANDS = [["ask", "hello"], ["chat"], ["serve"]]


@pytest.mark.parametrize("argv", COMMANDS)
def test_the_online_model_is_the_default(chosen, argv, monkeypatch):
    for value in (None, "", "0", "false", "No"):
        if value is not None:
            monkeypatch.setenv("TUXLY_OFFLINE", value)
        assert cli.main(argv) == 0
    assert chosen == [FakeBackend] * 5


@pytest.mark.parametrize("argv", COMMANDS)
def test_offline_is_chosen_the_same_way_everywhere(chosen, argv, monkeypatch, capsys):
    def never(*_):
        raise AssertionError("the online model was used")

    monkeypatch.setattr(agent_sdk, "AgentSdkBackend", never)
    monkeypatch.setattr(claude_api, "ClaudeApiBackend", never)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    assert cli.main([argv[0], "--offline", *argv[1:]]) == 0
    for value in ("1", "true", " YES "):
        monkeypatch.setenv("TUXLY_OFFLINE", value)
        assert cli.main(argv) == 0
    monkeypatch.delenv("TUXLY_OFFLINE")
    save_setting("connection", "offline_only")
    assert cli.main(argv) == 0
    assert chosen == ["offline"] * 5
    output = capsys.readouterr()
    # The window reads the first line of stdout, so the note can't go there.
    assert output.out == ""
    assert "offline model small" in output.err


@pytest.mark.parametrize("value", ["2", "offline", "ture"])
def test_an_unclear_setting_never_means_online(chosen, monkeypatch, capsys, value):
    monkeypatch.setenv("TUXLY_OFFLINE", value)
    with pytest.raises(SystemExit) as error:
        cli.main(["ask", "hello"])
    assert error.value.code == 2
    assert "TUXLY_OFFLINE must be 1 or 0" in capsys.readouterr().err
    assert chosen == []


def test_a_failing_offline_model_does_not_fall_back(monkeypatch, capsys):
    def never(*_):
        raise AssertionError("the online model was used")

    monkeypatch.setattr(agent_sdk, "AgentSdkBackend", never)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:1")
    assert cli.main(["ask", "--offline", "hello"]) == 1
    assert "Ollama" in capsys.readouterr().err
