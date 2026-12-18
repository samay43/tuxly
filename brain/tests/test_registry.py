import inspect

import pytest
from jsonschema import Draft202012Validator

from tuxly_brain.tools import TOOLS, run_tool


def test_the_four_tools_are_registered():
    assert set(TOOLS) == {"network_status", "recent_logs", "services", "system_overview"}


@pytest.mark.parametrize("tool", TOOLS.values(), ids=lambda tool: tool.name)
def test_tool_is_fully_described(tool):
    assert tool.name and tool.description and tool.progress
    Draft202012Validator.check_schema(tool.input_schema)
    assert tool.input_schema["type"] == "object"
    assert tool.input_schema["additionalProperties"] is False
    assert set(tool.input_schema["properties"]) == set(inspect.signature(tool.func).parameters)


def test_unknown_tool_and_arguments_are_errors(commands):
    assert run_tool("rm", {}).is_error
    result = run_tool("services", {"command": "reboot"})
    assert result.is_error
    assert "command" in result.text
    assert commands.calls == []
