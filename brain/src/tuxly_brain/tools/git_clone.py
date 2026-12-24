"""Downloads a copy of a git repository into the home folder."""

import re
from typing import Any

from .base import Change, ChangeTool, Label, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, commands_change, home_path, is_hidden, short
from .web import CODE_HOSTS, check_url

PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
# Only GitLab has groups inside groups.
MAX_PARTS = {"gitlab.com": 8}
SIGN_IN = (
    "If the repository is private, the person has to sign in first, in their own terminal. For "
    "GitHub: `gh auth login`, then `gh auth setup-git`. Never ask for a password or token."
)
# git must fail instead of asking for a password, and use nothing but https.
SETTINGS = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "/bin/false",
    "GIT_ALLOW_PROTOCOL": "https",
}


def _repository(url: Any) -> tuple[str, str]:
    """Return the address to clone, and the name of the repository."""
    parts = check_url(url, CODE_HOSTS)
    path = parts.path.strip("/").removesuffix(".git").split("/")
    if (
        parts.query
        or parts.fragment
        or not 2 <= len(path) <= MAX_PARTS.get(parts.hostname or "", 2)
        or not all(PART.fullmatch(part) for part in path)
    ):
        raise ToolInputError(
            "the address must be the one of the repository itself, such as "
            "https://github.com/samay43/tuxly"
        )
    return f"https://{parts.hostname}/{'/'.join(path)}.git", path[-1]


def clone_repository(url: str, reason: str, folder: str = "~/Projects") -> Change:
    address, name = _repository(url)
    parent = home_path(folder)
    if is_hidden(parent):
        raise ToolRefused("a repository can't go into a hidden folder, where settings are kept.")
    if parent.exists() and not parent.is_dir():
        raise ToolRefused(f"{short(parent)} is a file.")
    target = parent / name

    def check() -> None:
        # Also a link that leads nowhere, which exists() would miss.
        if target.exists() or target.is_symlink():
            raise ToolRefused(
                f"{short(target)} already exists, and existing folders are never overwritten."
            )

    check()
    return commands_change(
        [["git", "clone", "--", address, str(target)]],
        f"Downloads the code from {address} into the new folder {short(target)}. "
        "Nothing in it is run.",
        "low",
        reason,
        done=f"Cloned into {short(target)}.",
        failed=SIGN_IN,
        env=SETTINGS,
        check=check,
    )


def _detail(arguments: dict[str, Any]) -> Label | None:
    try:
        name = _repository(arguments.get("url"))[1]
    except (ToolInputError, ToolRefused, ToolFailed):
        return None
    return Label(f"preparing to clone {name}", f"cloned {name}")


TOOL = ChangeTool(
    name="clone_repository",
    description=(
        "Clone a git repository into a new folder in the person's home folder, if they approve. "
        f"Only https:// addresses on {', '.join(CODE_HOSTS)}. Never overwrites a folder."
    ),
    progress="preparing to clone a repository",
    finished="cloned a repository",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "https://github.com/owner/name"},
            "folder": {
                "type": "string",
                "description": (
                    "The folder to put it in. The repository gets its own folder inside this one."
                ),
                "default": "~/Projects",
            },
            "reason": REASON,
        },
        "required": ["url", "reason"],
        "additionalProperties": False,
    },
    plan=clone_repository,
)
