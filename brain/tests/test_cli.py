import pytest

from tuxly_brain import cli
from tuxly_brain.backends import Answer, Backend, BackendError, ToolStarted, agent_sdk


class FakeBackend(Backend):
    async def ask(self, question):
        yield ToolStarted("network_status")
        if question == "fail":
            raise BackendError("no connection")
        yield Answer(f"You asked: {question}")


@pytest.fixture(autouse=True)
def fake_backend(monkeypatch):
    monkeypatch.setattr(agent_sdk, "AgentSdkBackend", FakeBackend)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_parses_the_question():
    args = cli.build_parser().parse_args(["ask", " why is my wifi not working? "])
    assert args.command == "ask"
    assert args.question == "why is my wifi not working?"


@pytest.mark.parametrize("argv", [[], ["ask"], ["ask", "  "], ["fix", "wifi"]])
def test_rejects_bad_arguments(argv):
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2


def test_answer_goes_to_stdout_and_progress_to_stderr(capsys):
    assert cli.main(["ask", "hello"]) == 0
    output = capsys.readouterr()
    assert output.out.strip() == "You asked: hello"
    assert output.err.strip() == "→ checking network status"


def test_backend_error_sets_the_exit_code(capsys):
    assert cli.main(["ask", "fail"]) == 1
    assert "error: no connection" in capsys.readouterr().err


def test_warns_about_an_api_key_without_printing_it(capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    cli.main(["ask", "hello"])
    warning = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY is set" in warning
    assert "sk-secret" not in warning
