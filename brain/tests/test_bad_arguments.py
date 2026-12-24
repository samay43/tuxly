"""Models sometimes send arguments of the wrong type. That must come back to them as an error."""

import asyncio
import copy

import pytest

from tuxly_brain.backends import tool_label
from tuxly_brain.tools import TOOLS, use_tool, web

WRONG = [None, True, 7, 1.5, "", "x\ny", [], [None], [["a"]], {}, {"a": 1}]
VALID = {"boolean": False, "integer": 1, "string": "x", "array": ["x"]}


def _valid(schema):
    return schema["enum"][0] if "enum" in schema else VALID[schema["type"]]


CASES = [
    pytest.param(name, parameter, id=f"{name}-{parameter}")
    for name, tool in TOOLS.items()
    for parameter in tool.input_schema["properties"]
]


async def _never(change):
    return False


@pytest.mark.parametrize("name, parameter", CASES)
def test_a_wrong_type_never_crashes_a_tool(commands, home, monkeypatch, name, parameter):
    monkeypatch.setattr(web, "get_json", lambda *_: {})
    properties = TOOLS[name].input_schema["properties"]
    for value in WRONG:
        arguments = {key: copy.copy(_valid(schema)) for key, schema in properties.items()}
        arguments[parameter] = value
        assert tool_label(name, arguments).running
        assert asyncio.run(use_tool(name, arguments, _never)).text


@pytest.mark.parametrize("arguments", [None, True, 7, "path", ["path"]])
@pytest.mark.parametrize("name", TOOLS)
def test_arguments_that_are_not_an_object_are_an_error(commands, name, arguments):
    assert tool_label(name, arguments).running
    result = asyncio.run(use_tool(name, arguments, _never))
    assert result.is_error
    assert "must be an object" in result.text
    assert commands.calls == []


@pytest.mark.parametrize("arguments", [None, True, 7, 1.5, "status", {}, {"a": 1}, [None], [["a"]]])
def test_run_readonly_explains_wrong_arguments(commands, arguments):
    request = {"command": "systemctl", "arguments": arguments}
    result = asyncio.run(use_tool("run_readonly", request))
    assert result.is_error
    assert "must be a list of words" in result.text
    assert tool_label("run_readonly", request).running == TOOLS["run_readonly"].progress
    assert commands.calls == []
