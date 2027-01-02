"""Runs the commands that tools are built from.

Callers pass a complete argument list, and it only runs if it is in allowlist.yaml. Nothing goes
through a shell, and every failure comes back as text so that a missing command never crashes a
tool.
"""

import os
import shlex
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .allowlist import is_listed
from .redact import redact

TIMEOUT_SECONDS = 10
MAX_OUTPUT_CHARS = 8000

# The keys and settings of Tuxly's online models, such as ANTHROPIC_API_KEY. No command that Tuxly
# runs needs them, and an installer runs code from the internet.
OWN_SETTINGS = ("ANTHROPIC_", "CLAUDE_")

# Debian leaves the sbin folders, where rfkill lives, out of a normal user's PATH.
SEARCH_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Stronger than what the user has set.
FIXED_SETTINGS = {
    # Keeps the output in English, whatever the desktop language is.
    "LC_ALL": "C.UTF-8",
    # nmcli runs PAGER as a shell command, even without a terminal if CLICOLOR_FORCE is set.
    "PAGER": "",
    # Otherwise even `rustc --version` and `go version` can download a whole compiler.
    "RUSTUP_AUTO_INSTALL": "0",
    "GOTOOLCHAIN": "local",
}


@dataclass(frozen=True)
class CommandResult:
    """`note` explains a failure, or carries a warning the command printed.

    `returncode` is None when the command could not run or was stopped by the timeout, and
    `timed_out` tells the two apart.
    """

    stdout: str = ""
    note: str = ""
    stderr: str = ""
    returncode: int | None = None
    timed_out: bool = False


def environment() -> dict[str, str]:
    """What every program that a tool starts gets of Tuxly's own environment."""
    return {name: value for name, value in os.environ.items() if not name.startswith(OWN_SETTINGS)}


def _search_path(user_path: bool) -> str:
    if not user_path:
        return SEARCH_PATH
    # Only full paths, so that a program in the current folder is never picked up.
    own = [folder for folder in os.environ.get("PATH", "").split(":") if folder.startswith("/")]
    return ":".join([*own, SEARCH_PATH])


def is_there(program: str, *, user_path: bool = False) -> bool:
    """Would `run_command` find this program?"""
    return shutil.which(program, path=_search_path(user_path)) is not None


def run_command(
    argv: Sequence[str],
    timeout: int = TIMEOUT_SECONDS,
    *,
    user_path: bool = False,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    name = argv[0]
    if not is_listed(argv):
        return CommandResult(
            note=f"`{shlex.join(argv):.200}` is not on Tuxly's list of commands, so it was not run."
        )
    if os.geteuid() == 0:
        return CommandResult(note=f"Tuxly is running as root, so `{name}` was not run.")
    try:
        done = subprocess.run(
            list(argv),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={
                **environment(),
                **FIXED_SETTINGS,
                "PATH": _search_path(user_path),
                **(env or {}),
            },
            # Some tools read settings from the folder they start in.
            cwd="/",
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(note=f"`{name}` is not installed, so this check was skipped.")
    except PermissionError:
        return CommandResult(note=f"Not permitted to run `{name}`.")
    except subprocess.TimeoutExpired as error:
        # Python hands back whatever was printed so far as undecoded bytes.
        partial = (error.stdout or b"").decode("utf-8", errors="replace")
        if partial:
            note = f"`{name}` was stopped after {timeout} seconds, so this is incomplete."
        else:
            note = f"`{name}` gave no answer within {timeout} seconds."
        return CommandResult(stdout=partial, note=note, timed_out=True)
    except OSError as error:
        return CommandResult(note=f"Could not run `{name}`: {error}")

    stderr = done.stderr.strip()
    note = stderr
    if done.returncode != 0:
        note = f"`{name}` exited with code {done.returncode}. {note}".strip()
    return CommandResult(done.stdout.strip("\n"), note, stderr, done.returncode)


def truncate(text: str, *, keep_end: bool = False) -> str:
    """Cut long text, keeping the start, or the end when the newest lines come last."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    marker = f"[output cut to {MAX_OUTPUT_CHARS} characters]"
    if keep_end:
        return f"{marker}\n{text[-MAX_OUTPUT_CHARS:]}"
    return f"{text[:MAX_OUTPUT_CHARS]}\n{marker}"


def section(title: str, body: str, note: str = "", *, keep_end: bool = False) -> str:
    """Format one part of a tool's report, without secrets."""
    # Before cutting, so that no half of a secret is left at the edge.
    body, note = redact(body), redact(note)
    parts = [f"## {title}"]
    if body:
        parts.append(truncate(body, keep_end=keep_end))
    if note:
        parts.append(f"Note: {truncate(note)}")
    if not body and not note:
        parts.append("(no output)")
    return "\n".join(parts)


def command_section(title: str, argv: Sequence[str]) -> str:
    result = run_command(argv)
    return section(title, result.stdout, result.note)
