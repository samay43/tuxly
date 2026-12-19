"""Prompt text, kept in Markdown files so it can be edited without touching code."""

from importlib.resources import files


def load_system_prompt() -> str:
    return files(__name__).joinpath("system.md").read_text(encoding="utf-8")
