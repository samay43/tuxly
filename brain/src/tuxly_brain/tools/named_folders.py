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


def _patterns(parts: Sequence[str]) -> list[re.Pattern[str]]:
    """How people write a folder that is at these parts below the home folder."""
    inside = "/".join(parts)
    homes = {str(Path.home()), str(Path.home().resolve())}
    paths = [f"{start}/{inside}" for start in ("~", "$HOME", *homes)]
    # A part of the path, such as "Projects/tuxly".
    paths += ["/".join(parts[start:]) for start in range(len(parts) - 1)]
    names = [parts[-1]] if len(parts[-1]) >= MIN_NAME else []
    # ~/projects and ~/Projects are two folders. But at the start of a sentence, people write
    # "Tuxly" for tuxly.
    spellings = [*((path, 0) for path in paths), *((name, re.IGNORECASE) for name in names)]
    return [
        # Not in the middle of a word, a longer path or a web address.
        re.compile(rf"(?<![\w/~.@:$-]){re.escape(text)}/?(?![\w/-])(?!\.\w)", flags)
        for text, flags in spellings
    ]


def is_named(parts: Sequence[str]) -> bool:
    """Did the person write the path or the name of exactly this folder?

    A path names only the folder at its end, not the ones on the way, and not what is inside.
    """
    # A shell writes "My\ Projects" for "My Projects".
    texts = [
        text for message in _messages.get() for text in (message, re.sub(r"\\(.)", r"\1", message))
    ]
    return any(pattern.search(text) for pattern in _patterns(parts) for text in texts)
