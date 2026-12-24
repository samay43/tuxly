"""The `tuxly` command."""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from contextlib import aclosing, suppress

from . import __version__
from .backends import Backend, Done, Failed, ToolStarted
from .backends.conversation import Conversation
from .terminal import show_plan_step, terminal_approval

API_KEY_WARNING = (
    "warning: ANTHROPIC_API_KEY is set, so it will be used instead of your Claude login and the "
    "API account will be charged. Run `unset ANTHROPIC_API_KEY` to use your login."
)

CHAT_WELCOME = (
    "Ask Tuxly about this computer. It remembers this chat until you leave.\n"
    "/new starts a new chat, /exit leaves, and Ctrl+C stops an answer."
)


def _question(text: str) -> str:
    text = text.strip()
    if not text:
        raise argparse.ArgumentTypeError("the question is empty")
    return text


def _port(text: str) -> int:
    port = int(text)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("the port must be between 0 and 65535")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuxly", description="An AI agent that helps with your Linux system."
    )
    parser.add_argument("--version", action="version", version=f"tuxly {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser(
        "ask", help="ask a question about this system", description="Asks you before every change."
    )
    ask.add_argument("question", type=_question, help='for example "why is my wifi not working?"')
    commands.add_parser(
        "chat",
        help="have a conversation, with follow-up questions",
        description="Remembers what was said until you leave. Asks you before every change.",
    )
    serve = commands.add_parser(
        "serve",
        help="start the local server for the desktop window",
        description="Listens on this computer only, and prints its port and token as JSON.",
    )
    serve.add_argument("--port", type=_port, default=0, help="default: any free port")
    memory = commands.add_parser("memory", help="see or delete what Tuxly remembers")
    actions = memory.add_subparsers(dest="action", required=True)
    actions.add_parser("show", help="show everything Tuxly remembers")
    clear = actions.add_parser("clear", help="delete everything Tuxly remembers")
    clear.add_argument("--yes", action="store_true", help="don't ask first")
    return parser


def show_memory() -> None:
    from .tools import memory, memory_store

    profile = memory_store.load_profile()
    notes = memory_store.load_notes()
    preferences = memory_store.load_preferences()
    print(f"Stored in {memory_store.memory_path()}")
    print(f"\nPreferences\n{memory.format_preferences(preferences) or 'None yet.'}")
    print("\nNotes, newest first")
    print("\n".join(map(memory.format_note, notes)) or "None yet.")
    if profile is None:
        print("\nThis computer\nNothing yet.")
    else:
        print(f"\nThis computer, checked on {profile.checked_at:%Y-%m-%d}\n\n{profile.text}")


def clear_memory(confirmed: bool) -> int:
    from .tools import memory_store

    if not confirmed:
        try:
            reply = input("Delete everything Tuxly remembers? This can't be undone. [y/N] ")
        except EOFError:
            reply = ""
        if reply.strip().lower() not in ("y", "yes"):
            print("Nothing was deleted.")
            return 1
    print("Tuxly's memory was deleted." if memory_store.clear() else "There was nothing to delete.")
    return 0


def run_memory(args: argparse.Namespace) -> int:
    from .tools import ToolFailed

    try:
        if args.action == "clear":
            return clear_memory(args.yes)
        show_memory()
    except (ToolFailed, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


async def ask(backend: Backend, question: str, conversation: Conversation | None = None) -> int:
    """Print the answer to stdout, and progress to stderr so that it can be piped away."""
    answer = backend.ask(question, terminal_approval(), conversation, show_plan_step)
    async with aclosing(answer) as events:
        async for event in events:
            match event:
                case ToolStarted(label=label):
                    print(f"→ {label}", file=sys.stderr, flush=True)
                case Done(answer):
                    print(f"\n{answer}")
                case Failed(message):
                    print(f"error: {message}", file=sys.stderr)
                    return 1
    return 0


def chat(backend: Backend) -> int:
    """Answer questions until the user leaves. Ctrl+C stops an answer, but not the chat."""
    # Gives input() the arrow keys and earlier questions.
    with suppress(ImportError):
        import readline  # noqa: F401

    print(CHAT_WELCOME, file=sys.stderr)
    conversation = Conversation()
    while True:
        try:
            question = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return 0
        match question:
            case "":
                continue
            case "/exit" | "/quit":
                return 0
            case "/new":
                conversation = Conversation()
                print("Started a new chat.", file=sys.stderr)
                continue
        try:
            asyncio.run(ask(backend, question, conversation))
        except KeyboardInterrupt:
            print("\nStopped.", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "memory":
        return run_memory(args)
    if os.environ.get("ANTHROPIC_API_KEY"):
        print(API_KEY_WARNING, file=sys.stderr)

    # Imported late so that --help and usage errors stay fast.
    from .backends.agent_sdk import AgentSdkBackend

    try:
        if args.command == "ask":
            return asyncio.run(ask(AgentSdkBackend(), args.question))
        if args.command == "chat":
            return chat(AgentSdkBackend())

        from .server import serve

        try:
            serve(AgentSdkBackend(), args.port)
        except OSError as error:
            print(f"error: could not start the server: {error}", file=sys.stderr)
            return 1
    except KeyboardInterrupt:
        return 130
    return 0
