import inspect

import pytest
from jsonschema import Draft202012Validator

from tuxly_brain.tools import TOOLS, ChangeTool, run_tool


def test_exactly_these_tools_are_registered():
    assert set(TOOLS) == {
        "add_note",
        "add_vendor_repository",
        "change_service",
        "cleanup_candidates",
        "clone_repository",
        "create_folder",
        "developer_packages",
        "disk_usage",
        "disks_and_partitions",
        "download_file",
        "edit_config_file",
        "fix_hardware",
        "flatpak_app",
        "hardware_status",
        "largest_files",
        "largest_folders",
        "list_folder",
        "machine_profile",
        "network_status",
        "read_config_file",
        "recall_memory",
        "recent_logs",
        "run_plan",
        "run_readonly",
        "search_flathub",
        "services",
        "set_preference",
        "system_overview",
        "system_packages",
    }


@pytest.mark.parametrize("tool", TOOLS.values(), ids=lambda tool: tool.name)
def test_tool_is_fully_described(tool):
    assert tool.name and tool.description and tool.progress
    assert tool.finished and tool.finished != tool.progress
    Draft202012Validator.check_schema(tool.input_schema)
    assert tool.input_schema["type"] == "object"
    assert tool.input_schema["additionalProperties"] is False
    parameters = inspect.signature(
        tool.plan if isinstance(tool, ChangeTool) else tool.func
    ).parameters
    assert set(tool.input_schema["properties"]) == set(parameters)
    required = {name for name, p in parameters.items() if p.default is p.empty}
    assert set(tool.input_schema.get("required", [])) == required


def test_unknown_tool_and_arguments_are_errors(commands):
    assert run_tool("rm", {}).is_error
    result = run_tool("services", {"command": "reboot"})
    assert result.is_error
    assert "command" in result.text
    result = run_tool("largest_folders", {})
    assert result.is_error
    assert "Missing arguments: path" in result.text
    assert commands.calls == []
