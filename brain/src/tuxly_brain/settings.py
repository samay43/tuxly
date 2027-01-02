"""What the user chose about how Tuxly works.

The brain keeps this, not the window, so that the window and the terminal agree and it outlasts a
restart.
"""

from dataclasses import dataclass
from typing import Literal

from .prompts import DEFAULT_MODE, MODES, Mode
from .tools import ToolFailed, memory_store

# `automatic`: the online model, and the offline one while there is no connection.
Connection = Literal["automatic", "offline_only"]


@dataclass(frozen=True)
class Settings:
    """`problem` says why these aren't what the user chose, if that can't be read."""

    mode: Mode = DEFAULT_MODE
    connection: Connection = "automatic"
    problem: str | None = None


def load_settings() -> Settings:
    """`mode` is the same preference that the model saves when someone tells it what they prefer.

    `connection` can't be changed by the model. If it isn't clear what the user chose, nothing may
    go online.
    """
    try:
        saved = memory_store.load_preferences()
    except ToolFailed as error:
        return Settings(connection="offline_only", problem=str(error))
    mode = next((mode for mode in MODES if mode == saved.get("mode")), DEFAULT_MODE)
    online = saved.get("connection", "automatic") == "automatic"
    return Settings(mode, "automatic" if online else "offline_only")


def save_setting(name: Literal["mode", "connection"], value: Mode | Connection) -> None:
    """Raises ToolFailed if it can't be saved."""
    memory_store.save_preference(name, value)
