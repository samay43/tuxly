"""Prompt text, kept in Markdown files so it can be edited without touching code."""

from importlib.resources import files


def load_system_prompt(*, chat: bool = False) -> str:
    """`chat` tells the model that the person can reply, and that it sees what was said before."""
    parts = ("system.md", "chat.md" if chat else "single.md")
    return "\n".join(files(__name__).joinpath(part).read_text(encoding="utf-8") for part in parts)
