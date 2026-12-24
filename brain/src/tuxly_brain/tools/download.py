"""Downloads one file into ~/Downloads. It is never opened, run or installed."""

import hashlib
import os
import re
import shutil
import tempfile
import threading
from http.client import HTTPException
from typing import Any
from urllib.parse import unquote

from .base import Change, ChangeTool, Effect, NothingDone, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, check_reason, home_path, new_file_mode, short
from .folders import readable_size
from .web import CODE_HOSTS, check_url, open_url

# raw.githubusercontent.com has single files from GitHub repositories.
HOSTS = (*CODE_HOSTS, "raw.githubusercontent.com")
# GitHub keeps release files and archives here, and sends downloads on to them.
REDIRECT_HOSTS = (
    *HOSTS,
    "codeload.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
)
FILE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+~ -]{0,199}")
MAX_BYTES = 10 * 1024**3
KEEP_FREE = 1024**3
CHUNK = 1024 * 1024


def _file_name(url: Any) -> str:
    name = unquote(check_url(url, HOSTS).path).rsplit("/", 1)[-1]
    if not FILE_NAME.fullmatch(name):
        raise ToolInputError("the address must end with the name of a file")
    return name


def download_file(url: str, reason: str) -> Change:
    name = _file_name(url)
    folder = home_path("~/Downloads")
    target = folder / name
    stopped = threading.Event()

    def check() -> None:
        if target.exists() or target.is_symlink():
            raise ToolRefused(
                f"{short(target)} already exists, and existing files are never overwritten."
            )

    def make() -> str:
        check()
        digest, size = hashlib.sha256(), 0
        try:
            folder.mkdir(parents=True, exist_ok=True)
            limit = min(MAX_BYTES, shutil.disk_usage(folder).free - KEEP_FREE)
            # A temporary name shows that the file isn't complete. It is removed in any case.
            with (
                open_url(url, REDIRECT_HOSTS) as response,
                tempfile.NamedTemporaryFile(dir=folder, prefix=f".{name[:50]}.", suffix=".part")
                as file,
            ):  # fmt: skip
                expected = response.headers.get("Content-Length")
                while chunk := response.read(CHUNK):
                    if stopped.is_set():
                        raise NothingDone("The download was stopped. Nothing was saved.")
                    size += len(chunk)
                    if size > limit:
                        raise NothingDone(
                            f"Stopped after {readable_size(size)}, because the file is too large "
                            "or the disk is nearly full. Nothing was saved."
                        )
                    digest.update(chunk)
                    file.write(chunk)
                if expected is not None and expected.isdigit() and int(expected) != size:
                    raise NothingDone("The download was cut off. Nothing was saved.")
                file.flush()
                # Readable, but never executable.
                os.chmod(file.name, new_file_mode())
                # Unlike a rename, this fails if the name was taken in the meantime.
                os.link(file.name, target)
        except FileExistsError:
            raise ToolRefused(f"{short(target)} already exists.") from None
        except (OSError, HTTPException) as error:
            raise NothingDone(f"The download failed: {error}. Nothing was saved.") from None
        return (
            f"Saved as {short(target)}. It was not opened or run.\n"
            f"Size: {readable_size(size)} ({size} bytes)\n"
            f"SHA-256: {digest.hexdigest()}\n"
            "Compare the SHA-256 with the one on the website, if it has one."
        )

    check()
    return Change(
        command=f"download {url} to {target}",
        explanation=f"Saves the file as {short(target)}. It is not opened, run or installed.",
        risk="low",
        needs_root=False,
        make=make,
        reason=check_reason(reason),
        cancel=stopped.set,
    )


def _saved(url: str) -> Effect:
    target = home_path("~/Downloads") / _file_name(url)
    was_there = target.exists() or target.is_symlink()
    undo = f"delete the file {short(target)}"

    def check(result: str) -> None:
        try:
            with target.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
        except OSError as error:
            raise ToolFailed(f"{short(target)} can't be read: {error.strerror}") from None
        if digest not in result:
            raise ToolFailed(f"{short(target)} is not the file that was downloaded.")

    return Effect(
        action=f"download {url} to {short(target)}",
        expected=f"{short(target)} is there, with the SHA-256 of what was downloaded",
        undo=undo,
        check=check,
        undo_now=lambda old_version: undo if target.exists() and not was_there else "",
        creates=target,
    )


TOOL = ChangeTool(
    name="download_file",
    description=(
        "Download one file into ~/Downloads, if the person approves, and return its size and "
        f"SHA-256. Only https:// addresses on {', '.join(HOSTS)}. The file is never opened, run "
        "or installed, and nothing else can do that either."
    ),
    progress="preparing a download",
    finished="downloaded a file",
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The address of the file itself."},
            "reason": REASON,
        },
        "required": ["url", "reason"],
        "additionalProperties": False,
    },
    plan=download_file,
    effect=_saved,
)
