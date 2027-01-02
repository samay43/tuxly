"""The `tuxly` command."""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from contextlib import aclosing, suppress

from . import __version__, activity
from .backends import Backend, Done, Failed, ModelChosen, ToolStarted
from .backends.conversation import Conversation
from .settings import Settings, load_settings
from .terminal import show_progress, terminal_approval

CHARGE_WARNING = (
    "Using Claude with your own API key, from ANTHROPIC_API_KEY or from Tuxly's .env file.\n"
    "- Sent to Anthropic: your questions, the earlier messages of the chat, and what the checks "
    "find, which can include log lines, IP addresses and file names. This can also be Tuxly's "
    "notes about earlier problems, and parts of the files of a project that you name.\n"
    "- Every answer is charged to your API account.\n"
    "To use your Claude login instead, remove the key from both places. To send nothing, use "
    "--offline."
)

OFFLINE_VARIABLE = "TUXLY_OFFLINE"
OFFLINE_NOTE = (
    "Using the offline model {model}. Nothing is sent to an online model. "
    "The first answer can take a few minutes."
)

CHAT_WELCOME = (
    "Ask Tuxly about this computer. It remembers this chat until you leave.\n"
    "/new starts a new chat, /exit leaves, and Ctrl+C stops an answer."
)


def _offline_by_default() -> bool:
    """Anything unclear is an error, so that a typing mistake never means going online."""
    value = os.environ.get(OFFLINE_VARIABLE, "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("", "0", "false", "no", "off"):
        return False
    raise ValueError(f"{OFFLINE_VARIABLE} must be 1 or 0, not {value!r}")


def create_backend(offline: bool, window: bool) -> Backend:
    """The one place that knows all models. Which one answers is decided for each question."""
    # Imported late so that --help and usage errors stay fast, and so that the code for the online
    # model is not even loaded while Tuxly stays offline.
    from .backends.claude_key import key_from_file, take_key
    from .backends.ollama import OllamaBackend
    from .backends.switching import SwitchingBackend

    # Also for the offline model, which has no use for it.
    key = take_key()

    def online() -> Backend:
        api_key, warning = (key, None) if key else key_from_file()
        if warning:
            print(f"Warning: {warning}", file=sys.stderr)
        if not api_key:
            from .backends.agent_sdk import AgentSdkBackend

            return AgentSdkBackend()
        from .backends.claude_api import ClaudeApiBackend

        print(CHARGE_WARNING, file=sys.stderr)
        backend = ClaudeApiBackend(api_key)
        if not window:
            # It was just said in the terminal. The window has to show it, and ask.
            backend.notice = None
        return backend

    local = OllamaBackend()
    if offline or load_settings().connection == "offline_only":
        print(OFFLINE_NOTE.format(model=local.model), file=sys.stderr)
        return SwitchingBackend(local, None if offline else online)
    backend = SwitchingBackend(local, online)
    # Now, because the cost has to be said before the first question is typed.
    _ = backend.online
    return backend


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
    # The same choice for every command that uses a model.
    model = argparse.ArgumentParser(add_help=False)
    model.add_argument(
        "--offline",
        action="store_true",
        help=f"use the model on this computer, through Ollama (or set {OFFLINE_VARIABLE}=1)",
    )
    ask = commands.add_parser(
        "ask",
        parents=[model],
        help="ask a question about this system",
        description="Asks you before every change.",
    )
    ask.add_argument("question", type=_question, help='for example "why is my wifi not working?"')
    commands.add_parser(
        "chat",
        parents=[model],
        help="have a conversation, with follow-up questions",
        description="Remembers what was said until you leave. Asks you before every change.",
    )
    serve = commands.add_parser(
        "serve",
        parents=[model],
        help="start the local server for the desktop window",
        description="Listens on this computer only, and prints its port and token as JSON.",
    )
    serve.add_argument("--port", type=_port, default=0, help="default: any free port")
    activity.add_command(commands)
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
    # Reading them would create the file.
    before = load_settings() if memory_store.memory_path().exists() else Settings()
    if before.connection == "offline_only" and not before.problem:
        # Deleting notes must not be what sends the next question to an online model.
        memory_store.clear_except_connection()
        print("Tuxly's memory was deleted. Your choice to stay offline was kept.")
        return 0
    print("Tuxly's memory was deleted." if memory_store.clear() else "There was nothing to delete.")
    if before.problem:
        print("If you had chosen to stay offline, choose it again. Tuxly can go online now.")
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
    settings = load_settings()
    if settings.problem:
        print(f"warning: using the {settings.mode} mode. {settings.problem}", file=sys.stderr)
    answer = backend.ask(question, terminal_approval(), conversation, show_progress, settings.mode)
    async with aclosing(answer) as events:
        async for event in events:
            match event:
                case ModelChosen(text=text):
                    if text:
                        print(text, file=sys.stderr, flush=True)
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
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "activity":
        return activity.run_command(args)
    if args.command == "memory":
        return run_memory(args)
    try:
        offline = args.offline or _offline_by_default()
    except ValueError as error:
        parser.error(str(error))

    try:
        backend = create_backend(offline, window=args.command == "serve")
        if args.command == "ask":
            return asyncio.run(ask(backend, args.question))
        if args.command == "chat":
            return chat(backend)

        from .server import serve

        try:
            serve(backend, args.port)
        except OSError as error:
            print(f"error: could not start the server: {error}", file=sys.stderr)
            return 1
    except KeyboardInterrupt:
        return 130
    return 0
