"""Asks for approval in the terminal."""

import asyncio
import sys

from .tools import Approve, Change

YES = ("y", "yes")


def describe(change: Change) -> str:
    lines = [
        "",
        "Tuxly wants to make a change:",
        "",
        f"    {change.command}",
        "",
    ]
    # Before the rest, so that a long list doesn't push the explanation off the screen.
    if change.details:
        lines += [*(f"    {line}" for line in change.details.splitlines()), ""]
    lines.append(f"  What it does: {change.explanation}")
    if change.reason:
        lines.append(f"  Why:          {change.reason}")
    lines.append(f"  Risk:         {change.risk}")
    if change.needs_root:
        lines.append("  Password:     the system may ask for it. Tuxly never sees it.")
    return "\n".join(lines)


async def _read_line() -> str:
    """Wait for a line without blocking, so that Ctrl+C works and the model stays connected."""
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    loop.add_reader(sys.stdin.fileno(), ready.set)
    try:
        await ready.wait()
    finally:
        loop.remove_reader(sys.stdin.fileno())
    return sys.stdin.readline()


def _forget_typed_keys() -> None:
    """A "y" typed before the question appeared must not answer it."""
    import termios

    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def terminal_approval() -> Approve | None:
    """Return None if there is no one to ask, for example in a script or a pipe."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return None
    # The model can ask for several changes at once. They are shown one by one.
    lock = asyncio.Lock()

    async def approve(change: Change) -> bool:
        async with lock:
            print(describe(change), file=sys.stderr)
            _forget_typed_keys()
            print("\nMake this change? [y/N] ", end="", file=sys.stderr, flush=True)
            approved = (await _read_line()).strip().lower() in YES
            print("Working on it..." if approved else "Not changed.", file=sys.stderr)
            return approved

    return approve
