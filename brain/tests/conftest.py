import subprocess

import pytest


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


@pytest.fixture
def commands(monkeypatch):
    fake = FakeCommands()
    monkeypatch.setattr("tuxly_brain.tools.runner.subprocess.run", fake)
    return fake
