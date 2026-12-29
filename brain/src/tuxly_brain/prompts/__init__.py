"""Prompt text, kept in Markdown files so it can be edited without touching code."""

from importlib.resources import files
from typing import Literal, get_args

# Who the answers are written for. It changes nothing about the tools or the safety rules.
Mode = Literal["beginner", "expert"]
MODES: tuple[Mode, ...] = get_args(Mode)
DEFAULT_MODE: Mode = "beginner"


def load_system_prompt(*, chat: bool = False, mode: Mode = DEFAULT_MODE) -> str:
    """`chat` tells the model that the person can reply, and that it sees what was said before."""
    parts = ("system.md", "chat.md" if chat else "single.md", f"{mode}.md")
    return "\n".join(files(__name__).joinpath(part).read_text(encoding="utf-8") for part in parts)
