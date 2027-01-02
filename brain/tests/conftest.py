import asyncio
import subprocess

import pytest

from tuxly_brain.tools import (
    TOOLS,
    ChangeTool,
    change_service,
    cleanup,
    config_files,
    disk_health,
    system_packages,
    updates,
    use_tool,
    vendor_repositories,
)
from tuxly_brain.tools.root_helper import Reply


class FakeCommands:
    """Stands in for subprocess.run, so no test runs a real command."""

    def __init__(self):
        self.calls = []
        self._replies = []

    def reply(self, *prefix, stdout="", stderr="", code=0, error=None):
        """Set the reply to commands starting with these words. The last match wins."""
        self._replies.append((prefix, stdout, stderr, code, error))

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        for prefix, stdout, stderr, code, error in reversed(self._replies):
            if tuple(argv[: len(prefix)]) == prefix:
                if error is not None:
                    raise error
                return subprocess.CompletedProcess(argv, code, stdout, stderr)
        raise FileNotFoundError(argv[0])


@pytest.fixture(autouse=True)
def memory_folder(tmp_path):
    """Keep every test away from the real memory, chats and activity log.

    With its own patch, so that `monkeypatch.undo()` in a test can't end that.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
        patch.setattr("tuxly_brain.tools.activity_log.Recording.behind", set())
        yield tmp_path / "data" / "tuxly"


@pytest.fixture(autouse=True)
def no_real_key(tmp_path, monkeypatch):
    """Keep every test away from a real API key, and from the real API."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("tuxly_brain.backends.claude_key.ENV_FILE", tmp_path / ".env")
    # Nothing listens on this port.
    monkeypatch.setattr("tuxly_brain.backends.claude_api.ADDRESS", "http://127.0.0.1:1")
    monkeypatch.setattr("tuxly_brain.backends.agent_sdk.ADDRESS", "http://127.0.0.1:1")
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    return tmp_path / ".env"


@pytest.fixture
def commands(monkeypatch):
    fake = FakeCommands()
    monkeypatch.setattr("tuxly_brain.tools.kernels.own_files", lambda release: ["/boot/vmlinuz"])
    # Whose the running kernel is. Asked before anything is removed.
    fake.reply("rpm", "-qf", stdout="kernel-core 0:7.3.8-300.fc45.x86_64\n")
    fake.reply("dpkg-query", "--search", stdout="linux-image-7.0.0-14-generic: /boot/vmlinuz\n")
    monkeypatch.setattr("tuxly_brain.tools.runner.subprocess.run", fake)
    return fake


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty home folder, so that no test touches the real one."""
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    return folder


@pytest.fixture
def helper_requests(monkeypatch):
    """Record what would be sent to the root helper, instead of sending it."""
    requests = []

    def ask_helper(action, **fields):
        requests.append({"action": action, **fields})
        return Reply("done", "/var/backups/tuxly/x/file" if action == "write_file" else None)

    for module in (
        change_service,
        cleanup,
        config_files,
        disk_health,
        system_packages,
        updates,
        vendor_repositories,
    ):
        monkeypatch.setattr(module, "ask_helper", ask_helper)
    return requests


class Approver:
    """Answers the question that the user would see, and remembers what was shown."""

    def __init__(self, answer=True):
        self.answer = answer
        self.shown = []

    async def __call__(self, change):
        self.shown.append(change)
        return self.answer


@pytest.fixture
def act():
    """Use a tool like a model does. Returns the result and the changes that were shown."""

    def use(name, answer=True, /, **arguments):
        approver = Approver(answer)
        if isinstance(TOOLS[name], ChangeTool):
            arguments = {"reason": "You asked for it.", **arguments}
        result = asyncio.run(use_tool(name, arguments, approver))
        return result, approver.shown

    return use
