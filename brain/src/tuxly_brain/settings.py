"""What the user chose about how Tuxly works.

The brain keeps this, not the window, so that the window and the terminal agree and it outlasts a
restart.
"""

from .prompts import DEFAULT_MODE, MODES, Mode
from .tools import ToolFailed, memory_store


def current_mode() -> tuple[Mode, str | None]:
    """The mode, and why it is only the default if the choice can't be read.

    It is the same preference that the model saves when someone tells it what they prefer.
    """
    try:
        saved = memory_store.load_preferences().get("mode")
    except ToolFailed as error:
        return DEFAULT_MODE, str(error)
    return next((mode for mode in MODES if mode == saved), DEFAULT_MODE), None


def save_mode(mode: Mode) -> None:
    """Raises ToolFailed if it can't be saved."""
    memory_store.save_preference("mode", mode)
