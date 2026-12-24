"""The local server that the desktop window talks to."""

import asyncio
import json
import logging
import re
import secrets
import socket
from collections import OrderedDict
from contextlib import aclosing
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket
from starlette.datastructures import Headers, QueryParams
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from . import __version__
from .backends import Backend, Done, Event, Failed, event_to_dict
from .backends.conversation import Conversation
from .system_info import system_info

HOST = "127.0.0.1"
# The origins a Tauri window has on Linux: in a build, and in development, where the page comes
# from Vite. The port is set in app/vite.config.ts.
ALLOWED_ORIGINS = ("tauri://localhost", "http://localhost:1420")
MAX_QUESTION_LENGTH = 10_000
MAX_MESSAGE_BYTES = 64 * 1024
MAX_CHATS = 20
CHAT_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
INTERNAL_ERROR = (
    "Something went wrong inside Tuxly. Try again, or restart Tuxly if it keeps failing."
)

logger = logging.getLogger(__name__)


class LocalOnlyGuard:
    """Reject every request without the token or from an unknown web page.

    It wraps the whole app, so a new endpoint is protected without doing anything.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        problem = self._problem(scope)
        if problem is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            # Closing before accepting makes the server answer the handshake with a 403.
            await send({"type": "websocket.close", "code": 1008, "reason": problem[1]})
        else:
            status, message = problem
            await JSONResponse({"error": message}, status_code=status)(scope, receive, send)

    def _problem(self, scope: Scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        # Browsers always send an origin with a WebSocket. Programs such as curl send none, and
        # could fake one anyway, so for them only the token counts.
        origin = headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return 403, "origin not allowed"
        scheme, _, token = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            token = ""
        if not token and scope["type"] == "websocket":
            # Browser code can't set headers on a WebSocket.
            token = QueryParams(scope["query_string"]).get("token", "")
        if not secrets.compare_digest(token.encode(), self.token):
            return 401, "missing or wrong token"
        return None


class Conversations:
    """The chats that are open in the window, by the ID it gave them.

    The window uses a new connection for each question, so a chat can't belong to a connection.
    Only the last few are kept, because a chat that is over is never used again.
    """

    def __init__(self) -> None:
        self.chats: OrderedDict[str, Conversation] = OrderedDict()

    def get(self, chat_id: str) -> Conversation:
        conversation = self.chats.setdefault(chat_id, Conversation())
        self.chats.move_to_end(chat_id)
        while len(self.chats) > MAX_CHATS:
            self.chats.popitem(last=False)
        return conversation


def _parse(text: str | None) -> tuple[str, str | None] | None:
    """Return the question and its chat, or None for a stop message.

    Raises ValueError for anything else.
    """
    try:
        message = json.loads(text or "")
    except ValueError:
        raise ValueError("The message is not valid JSON.") from None
    match message:
        case {"type": "stop"}:
            return None
        case {"type": "ask", "question": str(question)} if question.strip():
            if len(question) > MAX_QUESTION_LENGTH:
                raise ValueError(f"The question is longer than {MAX_QUESTION_LENGTH} characters.")
            chat_id = message.get("chat")
            if chat_id is not None and not (
                isinstance(chat_id, str) and CHAT_ID.fullmatch(chat_id)
            ):
                raise ValueError("The chat ID may only have letters, digits and dashes.")
            return question.strip(), chat_id
    raise ValueError('Send {"type": "ask", "question": "..."} or {"type": "stop"}.')


class Chat:
    """One WebSocket connection, which answers one question at a time."""

    def __init__(
        self, websocket: WebSocket, backend: Backend, conversations: Conversations
    ) -> None:
        self.websocket = websocket
        self.backend = backend
        self.conversations = conversations
        # For questions without a chat ID. It lasts as long as the connection.
        self.own_conversation = Conversation()
        # The answer being written, or None once its last event is sent or it was stopped.
        self.current: asyncio.Task[None] | None = None
        # Also holds answers that are over but still cleaning up, which can take seconds.
        self.tasks: set[asyncio.Task[None]] = set()

    async def run(self) -> None:
        await self.websocket.accept()
        try:
            while True:
                message = await self.websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                await self._handle(message.get("text"))
        except WebSocketDisconnect:
            pass
        finally:
            for task in self.tasks:
                task.cancel()

    async def _handle(self, text: str | None) -> None:
        try:
            message = _parse(text)
        except ValueError as error:
            await self._reject(str(error))
            return
        if message is None:
            await self._stop()
        elif self.current is not None:
            await self._reject("Tuxly is still answering. Wait, or send a stop message first.")
        else:
            question, chat_id = message
            conversation = (
                self.own_conversation if chat_id is None else self.conversations.get(chat_id)
            )
            self.current = asyncio.create_task(self._answer(question, conversation))
            self.tasks.add(self.current)
            self.current.add_done_callback(self.tasks.discard)

    async def _reject(self, message: str) -> None:
        await self.websocket.send_json({"type": "rejected", "message": message})

    async def _stop(self) -> None:
        if self.current is None:
            return
        self.current.cancel()
        self.current = None
        await self.websocket.send_json({"type": "stopped"})

    async def _answer(self, question: str, conversation: Conversation) -> None:
        try:
            answer = self.backend.ask(question, conversation=conversation)
            async with aclosing(answer) as events:
                async for event in events:
                    await self._send(event)
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("The answer failed")
            await self._send(Failed(INTERNAL_ERROR, "internal"))

    async def _send(self, event: Event) -> None:
        """Send an event, unless its answer is already over. So each answer ends exactly once."""
        if asyncio.current_task() is not self.current:
            return
        if isinstance(event, Done | Failed):
            self.current = None
        await self.websocket.send_json(event_to_dict(event))


def create_app(backend: Backend, token: str) -> FastAPI:
    conversations = Conversations()
    # The interactive docs are off because they would need a way around the token.
    app = FastAPI(title="Tuxly", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnlyGuard, token=token)
    # Added last, so it runs first: it answers the window's preflight requests, which never
    # carry a token, and returns no data of its own.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET"],
        allow_headers=["Authorization"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    # Not async, so FastAPI runs it in a thread while it waits on commands.
    @app.get("/system")
    def system() -> dict[str, Any]:
        return system_info()

    @app.websocket("/chat")
    async def chat(websocket: WebSocket) -> None:
        await Chat(websocket, backend, conversations).run()

    return app


def open_socket(port: int = 0) -> socket.socket:
    """Listen on this computer only. Port 0 lets the system pick a free one."""
    return socket.create_server((HOST, port))


def ready_line(sock: socket.socket, token: str) -> str:
    """What the window reads to find the server."""
    host, port = sock.getsockname()
    ready: dict[str, Any] = {"event": "ready", "host": host, "port": port, "token": token}
    return json.dumps(ready)


def serve(backend: Backend, port: int = 0) -> None:
    token = secrets.token_urlsafe(32)
    config = uvicorn.Config(
        create_app(backend, token),
        # Request logs would contain the token from the WebSocket address.
        access_log=False,
        log_level="warning",
        ws_max_size=MAX_MESSAGE_BYTES,
        timeout_graceful_shutdown=3,
    )
    with open_socket(port) as sock:
        # The socket already accepts connections, so a client that connects now just waits.
        print(ready_line(sock, token), flush=True)
        uvicorn.Server(config).run(sockets=[sock])
