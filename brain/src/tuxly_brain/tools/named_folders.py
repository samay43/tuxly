"""Whether the person themselves pointed Tuxly at a folder.

A model can be talked into looking around by text in a log or a file. So what it says about the
person's wishes doesn't count here: only the person's own messages in this chat do.
"""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

# A shorter name is too often an ordinary word or letter. With its path, any folder can be named.
MIN_NAME = 3

# Empty unless a backend is answering, so a mistake elsewhere leads to a refusal.
_messages: ContextVar[tuple[str, ...]] = ContextVar("messages", default=())


@contextmanager
def messages_of_the_person(messages: Sequence[str]) -> Iterator[None]:
    """What the person wrote in this chat, for the tools that run inside this block."""
    token = _messages.set(tuple(messages))
    try:
        yield
    finally:
        _messages.reset(token)


def _spellings(parts: Sequence[str]) -> list[str]:
    """How people write a folder that is at these parts below the home folder."""
    inside = "/".join(parts)
    homes = {str(Path.home()), str(Path.home().resolve())}
    full = [f"{start}/{inside}" for start in ("~", "$HOME", *homes)]
    # "Projects/tuxly" or just "tuxly".
    ends = ["/".join(parts[start:]) for start in range(len(parts))]
    return full + [end for end in ends if len(end) >= MIN_NAME]


def is_named(parts: Sequence[str]) -> bool:
    """Did the person write the path or the name of exactly this folder?

    A path names only the folder at its end, not the ones on the way, and not what is inside.
    """
    for spelling in _spellings(parts):
        pattern = re.compile(
            # Not in the middle of a word, a longer path or a web address.
            rf"(?<![\w/~.@:$-]){re.escape(spelling)}/?(?![\w/-])(?!\.\w)",
            re.IGNORECASE,
        )
        for message in _messages.get():
            # A shell writes "My\ Projects" for "My Projects".
            if pattern.search(message) or pattern.search(re.sub(r"\\(.)", r"\1", message)):
                return True
    return False
