"""The local server that the desktop window talks to."""

import asyncio
import json
import logging
import re
import secrets
import socket
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import asdict, dataclass
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, WebSocket
from pydantic import BaseModel, ConfigDict, model_validator
from starlette.datastructures import Headers, QueryParams
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from . import __version__, activity
from .backends import Backend, Done, Event, Failed, event_to_dict
from .backends.base import NOTICE_OPEN
from .backends.conversation import ModelUsed
from .chat_history import ChatHistory, ChatState, Recording
from .chat_store import ChatDeletedError, HistoryError
from .prompts import DEFAULT_MODE, MODES, Mode
from .settings import Connection, load_settings, save_setting
from .system_info import system_info
from .tools import Change, ChangeEnded, Plan, PlannedStep, PlanStep, ToolFailed, ToolResult
from .tools.redact import redact

HOST = "127.0.0.1"
# The origins a Tauri window has on Linux: in a build, and in development, where the page comes
# from Vite. The port is set in app/vite.config.ts.
ALLOWED_ORIGINS = ("tauri://localhost", "http://localhost:1420")
MAX_QUESTION_LENGTH = 10_000
MAX_MESSAGE_BYTES = 64 * 1024
MAX_CHATS = 20
# Long enough to read a list of packages or look something up. After that, the system may no
# longer be as it was when the change was worked out.
APPROVAL_TIMEOUT = 10 * 60
MAX_RESULT_CHARS = 2000
CHAT_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
INTERNAL_ERROR = (
    "Something went wrong inside Tuxly. Try again, or restart Tuxly if it keeps failing."
)
# Never the error's own text, which has paths and other details. They go to the log.
SETTINGS_PROBLEM = "Tuxly's memory can't be used. Try again, or run `tuxly memory show` to see why."
CHATS_LEFT = (
    "The chats are deleted, but parts of their text can still be in Tuxly's file. Tuxly tries to "
    "remove them again each time it starts."
)
STILL_ONLINE = (
    "The online model is still answering, so this can't be changed now. Stop the answer or wait "
    "until it is finished, then try again."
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
    Only the last few are kept. An older one comes back from the saved chats when it goes on.
    """

    def __init__(self) -> None:
        self.chats: OrderedDict[str, ChatState] = OrderedDict()
        self.deleted: set[str] = set()

    def get(self, chat_id: str) -> ChatState:
        """Raises ChatDeletedError if the chat was deleted since Tuxly started."""
        if chat_id in self.deleted:
            raise ChatDeletedError("This chat was deleted. Start a new chat to go on.")
        chat = self.chats.setdefault(chat_id, ChatState())
        self.chats.move_to_end(chat_id)
        while len(self.chats) > MAX_CHATS:
            self.chats.popitem(last=False)
        return chat

    def forget(self, chat_id: str) -> None:
        self.chats.pop(chat_id, None)
        self.deleted.add(chat_id)


@dataclass(frozen=True)
class Ask:
    question: str
    chat_id: str | None
    # The window shows this chat as a saved one.
    saved: bool
    # None means the one in the settings.
    mode: Mode | None


@dataclass(frozen=True)
class Stop:
    pass


@dataclass(frozen=True)
class Decision:
    """The user's answer to the approval request with this ID."""

    request_id: str
    approved: bool


def _parse(text: str | None) -> Ask | Stop | Decision:
    """Read a message from the window. Raises ValueError if it isn't one."""
    try:
        message = json.loads(text or "")
    except ValueError:
        raise ValueError("The message is not valid JSON.") from None
    match message:
        case {"type": "stop"}:
            return Stop()
        case {"type": "decision", "id": str(request_id)}:
            # Only a real true is a yes. Anything else in its place is a no.
            return Decision(request_id, message.get("approved") is True)
        case {"type": "ask", "question": str(question)} if question.strip():
            if len(question) > MAX_QUESTION_LENGTH:
                raise ValueError(f"The question is longer than {MAX_QUESTION_LENGTH} characters.")
            chat_id = message.get("chat")
            if chat_id is not None and not (
                isinstance(chat_id, str) and CHAT_ID.fullmatch(chat_id)
            ):
                raise ValueError("The chat ID may only have letters, digits and dashes.")
            saved = message.get("saved", False)
            if not isinstance(saved, bool):
                raise ValueError("saved must be true or false.")
            mode = message.get("mode")
            if mode is not None and mode not in MODES:
                raise ValueError(f"The mode must be one of: {', '.join(MODES)}.")
            return Ask(question.strip(), chat_id, saved, mode)
    raise ValueError("The message must be a question, a decision or a stop message.")


class SettingsChange(BaseModel):
    """What the window can change. The types are checked, and anything else is refused.

    Only what was sent is changed. The defaults are never used.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Mode = DEFAULT_MODE
    connection: Connection = "automatic"

    @model_validator(mode="after")
    def _not_empty(self) -> "SettingsChange":
        if not self.model_fields_set:
            raise ValueError("there is nothing to change")
        return self


Outcome = Literal["approved", "denied", "expired", "stopped"]


def _describe_change(change: Change, plan_id: str | None) -> dict[str, Any]:
    """Everything the user needs to decide. `kind` tells the window which card to show."""
    described = {
        "kind": "change",
        "command": change.command,
        "explanation": change.explanation,
        "risk": change.risk,
        "needs_root": change.needs_root,
        "reason": change.reason,
        "details": change.details,
        "only_reads": change.only_reads,
    }
    if change.part_of is not None:
        described["step"] = {
            "plan": plan_id,
            "number": change.part_of.number,
            "total": len(change.part_of.plan.steps),
            "difference": redact(change.difference),
        }
    return described


def _describe_step(step: PlannedStep) -> dict[str, Any]:
    """Field by field, because `arguments` can hold the content of a file and is never shown."""
    return {
        "action": step.action,
        "command": step.command,
        "explanation": step.explanation,
        "risk": step.risk,
        "needs_root": step.needs_root,
        "reason": redact(step.reason),
        "details": step.details,
        "expected": redact(step.expected),
        "unchecked": redact(step.unchecked),
        "undo": redact(step.undo),
        "backup_first": step.backup_first,
        "waits_for": step.waits_for,
    }


def _describe_plan(plan: Plan) -> dict[str, Any]:
    return {
        "kind": "plan",
        "goal": redact(plan.goal),
        "steps": [_describe_step(step) for step in plan.steps],
    }


def _progress(request_id: str, step: PlanStep) -> dict[str, Any]:
    return {
        "type": "plan_step",
        "id": request_id,
        "number": step.number,
        "status": step.status,
        # Already redacted by the plan. This makes sure of it.
        "message": redact(step.message),
        "undo": redact(step.undo),
    }


def _ended(request_id: str, outcome: Outcome) -> dict[str, Any]:
    return {"type": "approval_end", "id": request_id, "outcome": outcome}


def _not_saved(problem: str) -> dict[str, Any]:
    return {"type": "not_saved", "message": problem}


def _result(request_id: str, result: ToolResult | None) -> dict[str, Any]:
    """How an approved change went. The end of a long text says the most."""
    message = {"type": "approval_result", "id": request_id}
    if result is None:
        return {**message, "outcome": "unknown", "text": ""}
    # Already redacted by the tools. This makes sure of it.
    text = redact(result.text)
    if len(text) > MAX_RESULT_CHARS:
        text = f"[...]\n{text[-MAX_RESULT_CHARS:]}"
    return {**message, "outcome": "failed" if result.is_error else "done", "text": text}


class Approvals:
    """Asks the window about each change and each plan in one answer.

    Whatever goes wrong means no: only a true with the ID of the open request, on the same
    connection and in time, is a yes. The window is told how every request ended.
    """

    def __init__(self, send: Callable[[dict[str, Any]], Awaitable[None]], timeout: float) -> None:
        self.send = send
        self.timeout = timeout
        # The model can ask for several changes at once. They are shown one by one.
        self.lock = asyncio.Lock()
        self.closed = False
        # The request on screen. Its ID works once, because it is gone after the first reply.
        self.open: tuple[str, asyncio.Future[bool]] | None = None
        # Approved plans, and approved changes that are being made, with the ID of their request.
        self.approved: list[tuple[Change | Plan, str]] = []
        self.sending: set[asyncio.Task[bool]] = set()

    def _describe(self, asked: Change | Plan) -> dict[str, Any] | None:
        """The fields of the card, or None if the window can't show this in full.

        That includes a special kind of Change, which could do more than the card says, and a step
        of a plan that was never approved here.
        """
        if type(asked) is Change:
            plan_id = self._id_of(asked.part_of.plan) if asked.part_of else None
            return _describe_change(asked, plan_id) if plan_id or not asked.part_of else None
        if type(asked) is Plan and all(type(step) is PlannedStep for step in asked.steps):
            return _describe_plan(asked)
        return None

    def _id_of(self, approved: Change | Plan) -> str | None:
        # The same object, because another one can look the same.
        return next((id_ for entry, id_ in self.approved if entry is approved), None)

    async def approve(self, asked: Change | Plan) -> bool:
        described = self._describe(asked)
        if described is None:
            logger.error("The window can't show this %s", type(asked).__name__)
            return False
        if asked.not_logged:
            described["not_logged"] = asked.not_logged
        async with self.lock:
            request_id = secrets.token_urlsafe(16)
            reply: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            self.open = (request_id, reply)
            request = {"type": "approval", "id": request_id, "timeout_s": self.timeout}
            outcome: Outcome = "stopped"
            try:
                # Not wait_for: in Python 3.11 it can lose a cancellation that comes together with
                # the reply, and the change would be made after a stop.
                async with asyncio.timeout(self.timeout):
                    if await self._tell({**request, **described}):
                        outcome = "approved" if await reply else "denied"
            except TimeoutError:
                outcome = "expired"
            except asyncio.CancelledError:
                # Only this change was given up, or the window would have been told already.
                if self._take_open():
                    self._tell_later(_ended(request_id, "stopped"))
                raise
            self.open = None
            told = await self._tell(_ended(request_id, outcome))
            # Stop can come between the reply and this line. Then nothing was made yet.
            if outcome != "approved" or not told or self.closed:
                return False
            self.approved.append((asked, request_id))
            return True

    async def report(self, event: ChangeEnded | PlanStep) -> None:
        """Tell the window how an approved change went, or how far a plan is."""
        if isinstance(event, PlanStep):
            if plan_id := self._id_of(event.plan):
                await self._tell(_progress(plan_id, event))
        elif request_id := self._id_of(event.change):
            self.approved = [entry for entry in self.approved if entry[0] is not event.change]
            result = _result(request_id, event.result)
            await self._tell(
                {**result, "not_logged": event.not_logged} if event.not_logged else result
            )

    def decide(self, decision: Decision) -> bool:
        """Pass on the user's answer. Returns False if no such request is open."""
        if self.open is None:
            return False
        request_id, reply = self.open
        if request_id != decision.request_id or reply.done():
            return False
        reply.set_result(decision.approved)
        return True

    def close(self) -> str | None:
        """Say no to everything from now on. Returns the ID of the request that was open."""
        self.closed = True
        return self._take_open()

    def _take_open(self) -> str | None:
        if self.open is None:
            return None
        request_id, reply = self.open
        self.open = None
        if not reply.done():
            reply.set_result(False)
        return request_id

    async def _tell(self, message: dict[str, Any]) -> bool:
        """Send a message, unless the answer is over. Returns False if it can't have arrived."""
        if self.closed:
            return False
        try:
            await self.send(message)
        except (WebSocketDisconnect, RuntimeError):
            # Starlette raises RuntimeError when the connection is already closed.
            return False
        return True

    def _tell_later(self, message: dict[str, Any]) -> None:
        """For a task that was cancelled, which shouldn't wait for anything any more."""
        task = asyncio.create_task(self._tell(message))
        self.sending.add(task)
        task.add_done_callback(self.sending.discard)


class Chat:
    """One WebSocket connection, which answers one question at a time."""

    def __init__(
        self,
        websocket: WebSocket,
        backend: Backend,
        conversations: Conversations,
        history: ChatHistory,
        approval_timeout: float,
    ) -> None:
        self.websocket = websocket
        self.backend = backend
        self.conversations = conversations
        self.history = history
        self.approval_timeout = approval_timeout
        # For questions without a chat ID. It lasts as long as the connection, and isn't saved.
        self.own_chat = ChatState()
        # The answer being written, or None once its last event is sent or it was stopped.
        self.current: asyncio.Task[None] | None = None
        # Belongs to the current answer, so no request can outlive it or be answered from another
        # connection.
        self.approvals = Approvals(websocket.send_json, approval_timeout)
        # Saves the current answer. None for one without a chat ID.
        self.recording: Recording | None = None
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
            self.approvals.close()
            for task in self.tasks:
                task.cancel()

    async def _handle(self, text: str | None) -> None:
        try:
            message = _parse(text)
        except ValueError as error:
            await self._reject(str(error))
            return
        match message:
            case Stop():
                await self._stop()
            case Decision():
                if not self.approvals.decide(message):
                    await self._reject("This request is no longer open, so nothing was approved.")
            case Ask() if self.current is not None:
                await self._reject("Tuxly is still answering. Wait, or send a stop message first.")
            case Ask() if self.backend.notice is not None:
                # The backend refuses it too, but by then the question would be saved.
                await self._reject(NOTICE_OPEN)
            case Ask():
                try:
                    self._start(message)
                except ChatDeletedError as error:
                    await self._reject(str(error))

    def _start(self, message: Ask) -> None:
        if message.chat_id is None:
            chat, recording = self.own_chat, None
        else:
            chat = self.conversations.get(message.chat_id)
            recording = self.history.record(message.chat_id, message.question, chat, message.saved)

        async def tell(event: dict[str, Any]) -> None:
            await self.websocket.send_json(event)
            # Afterwards, because a yes that the window wasn't told about changes nothing.
            if recording is not None:
                recording.add(event)

        self.approvals = Approvals(tell, self.approval_timeout)
        self.recording = recording
        answer = self._answer(message, chat, self.approvals, recording)
        self.current = asyncio.create_task(answer)
        self.tasks.add(self.current)
        self.current.add_done_callback(self.tasks.discard)

    async def _reject(self, message: str) -> None:
        await self.websocket.send_json({"type": "rejected", "message": message})

    async def _stop(self) -> None:
        if self.current is None:
            return
        # First, because it can take a while until the tool that waits for a reply is cancelled.
        request_id = self.approvals.close()
        self.current.cancel()
        self.current = None
        recording = self.recording
        messages = self._last_messages(request_id, {"type": "stopped"})
        await self._tell_problem(recording)
        for message in messages:
            await self.websocket.send_json(message)

    def _last_messages(self, request_id: str | None, end: dict[str, Any]) -> list[dict[str, Any]]:
        """How the answer ends, and the request that was still open. Also saves them."""
        messages = [end] if request_id is None else [_ended(request_id, "stopped"), end]
        if self.recording is not None:
            for message in messages:
                self.recording.add(message)
        return messages

    async def _tell_problem(self, recording: Recording | None) -> None:
        """Say so if the answer isn't saved. Waits until everything so far is."""
        problem = await recording.new_problem() if recording is not None else None
        if problem is not None:
            await self.websocket.send_json(_not_saved(problem))

    async def _answer(
        self,
        message: Ask,
        chat: ChatState,
        approvals: Approvals,
        recording: Recording | None,
    ) -> None:
        try:
            if recording is not None:
                await recording.start()
            # The window sends the mode it shows. Other programs don't have to.
            mode = message.mode or (await asyncio.to_thread(load_settings)).mode
            if recording is not None:
                problem = await recording.new_problem()
                await self.websocket.send_json(
                    {"type": "saved"} if problem is None else _not_saved(problem)
                )
            answer = self.backend.ask(
                message.question, approvals.approve, chat.conversation, approvals.report, mode
            )
            async with aclosing(answer) as events:
                async for event in events:
                    await self._send(event)
        except WebSocketDisconnect:
            pass
        except HistoryError as error:
            # Deleted, or its earlier messages can't be read.
            await self._send(Failed(str(error)))
        except Exception:
            logger.exception("The answer failed")
            await self._send(Failed(INTERNAL_ERROR, "internal"))
        finally:
            approvals.close()
            if recording is not None:
                recording.close()

    async def _send(self, event: Event) -> None:
        """Send an event, unless its answer is already over. So each answer ends exactly once."""
        if asyncio.current_task() is not self.current:
            return
        message = event_to_dict(event)
        if not isinstance(event, Done | Failed):
            await self.websocket.send_json(message)
            if self.recording is not None:
                self.recording.add(message)
            return
        # The model can fail while the user is still deciding.
        messages = self._last_messages(self.approvals.close(), message)
        # A stop while this waits cancels it, so nothing more is sent.
        await self._tell_problem(self.recording)
        self.current = None
        for message in messages:
            await self.websocket.send_json(message)


def create_app(backend: Backend, token: str, approval_timeout: float = APPROVAL_TIMEOUT) -> FastAPI:
    conversations = Conversations()
    history = ChatHistory(backend.remembered)
    # The interactive docs are off because they would need a way around the token.
    app = FastAPI(title="Tuxly", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnlyGuard, token=token)
    # Added last, so it runs first: it answers the window's preflight requests, which never
    # carry a token, and returns no data of its own.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    # Not async, so FastAPI runs it in a thread while it waits on commands.
    @app.get("/system")
    def system() -> dict[str, Any]:
        return system_info()

    checking = asyncio.Lock()
    next_check: asyncio.Task[ModelUsed] | None = None

    async def check_model() -> ModelUsed:
        nonlocal next_check
        async with checking:
            # Who asks from here on gets a newer check, because something can have changed.
            next_check = None
            return await backend.model_in_use()

    @app.get("/model")
    async def model() -> dict[str, Any]:
        """One check runs and at most one more waits, no matter how many ask."""
        nonlocal next_check
        if next_check is None:
            next_check = asyncio.create_task(check_model())
        return {"model": await asyncio.shield(next_check)}

    # Not async for the same reason: it reads a file.
    @app.get("/settings")
    def settings() -> dict[str, Any]:
        saved = asdict(load_settings())
        if saved["problem"] is not None:
            logger.warning("The settings can't be read: %s", saved["problem"])
            saved["problem"] = SETTINGS_PROBLEM
        return saved

    @app.patch("/settings")
    async def change_settings(change: SettingsChange) -> JSONResponse:
        # Without waiting in between, so that no question can go online after this.
        if change.connection == "offline_only" and backend.answering_online:
            return JSONResponse({"error": STILL_ONLINE}, status_code=409)
        try:
            for name, value in change.model_dump(exclude_unset=True).items():
                save_setting(name, value)
        except ToolFailed as error:
            logger.warning("The settings can't be saved: %s", error)
            return JSONResponse({"error": SETTINGS_PROBLEM}, status_code=503)
        return JSONResponse(settings())

    activity.add_routes(app)

    @app.get("/notice")
    async def notice() -> dict[str, Any]:
        return {"notice": asdict(backend.notice) if backend.notice else None}

    @app.post("/notice/{notice_id}")
    async def confirm_notice(notice_id: str) -> dict[str, Any]:
        """Answers with the notice that is still open, if the ID was not the right one."""
        backend.confirm(notice_id)
        return await notice()

    @app.websocket("/chat")
    async def chat(websocket: WebSocket) -> None:
        await Chat(websocket, backend, conversations, history, approval_timeout).run()

    @app.exception_handler(HistoryError)
    async def history_problem(request: Request, error: HistoryError) -> JSONResponse:
        return JSONResponse({"error": str(error)}, status_code=503)

    @app.get("/chats")
    async def list_chats() -> dict[str, Any]:
        return {"chats": await history.run(history.store.list_chats)}

    @app.get("/chats/{chat_id}")
    async def open_chat(chat_id: str) -> JSONResponse:
        saved = await history.load(chat_id)
        if saved is None:
            return JSONResponse({"error": "This chat was deleted."}, status_code=404)
        return JSONResponse(asdict(saved))

    @app.delete("/chats/{chat_id}")
    async def delete_chat(chat_id: str) -> dict[str, Any]:
        problem = await history.run(history.store.delete_chat, chat_id)
        conversations.forget(chat_id)
        return {"problem": problem}

    @app.delete("/chats")
    async def delete_all_chats() -> dict[str, Any]:
        deleted, problem = await history.run(history.store.delete_all)
        for chat_id in deleted:
            conversations.forget(chat_id)
        if problem is not None:
            logger.warning("%s", problem)
        return {"deleted": deleted, "problem": None if problem is None else CHATS_LEFT}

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
