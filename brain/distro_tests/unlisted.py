"""Runs the tests' own commands, such as `--help`, which are not on Tuxly's list."""

from collections.abc import Sequence
from typing import Any

import pytest

from tuxly_brain.tools import runner


def run_command(argv: Sequence[str], *args: Any, **kwargs: Any) -> runner.CommandResult:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "is_listed", lambda argv: True)
        return runner.run_command(argv, *args, **kwargs)
