"""The `tuxly` command."""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from contextlib import aclosing

from . import __version__
from .backends import Answer, Backend, BackendError, ToolStarted
from .tools import TOOLS

API_KEY_WARNING = (
    "warning: ANTHROPIC_API_KEY is set, so it will be used instead of your Claude login and the "
    "API account will be charged. Run `unset ANTHROPIC_API_KEY` to use your login."
)


def _question(text: str) -> str:
    text = text.strip()
    if not text:
        raise argparse.ArgumentTypeError("the question is empty")
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuxly", description="An AI agent that helps with your Linux system."
    )
    parser.add_argument("--version", action="version", version=f"tuxly {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser(
        "ask", help="ask a question about this system", description="Looks, but changes nothing."
    )
    ask.add_argument("question", type=_question, help='for example "why is my wifi not working?"')
    return parser


async def ask(backend: Backend, question: str) -> None:
    """Print the answer to stdout, and progress to stderr so that it can be piped away."""
    async with aclosing(backend.ask(question)) as events:
        async for event in events:
            match event:
                case ToolStarted(name):
                    label = TOOLS[name].progress if name in TOOLS else name
                    print(f"→ {label}", file=sys.stderr, flush=True)
                case Answer(text):
                    print(f"\n{text}")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if os.environ.get("ANTHROPIC_API_KEY"):
        print(API_KEY_WARNING, file=sys.stderr)

    # Imported late so that --help and usage errors stay fast.
    from .backends.agent_sdk import AgentSdkBackend

    try:
        asyncio.run(ask(AgentSdkBackend(), args.question))
    except BackendError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
