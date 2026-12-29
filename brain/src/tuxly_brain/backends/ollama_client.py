"""Talks to Ollama on this computer, and to nothing else.

It uses Python's own HTTP client on purpose. That one ignores proxy settings and doesn't follow
redirects, so there is no way for a question to end up on another computer.
"""

import asyncio
import ipaddress
import json
import os
import socket
import threading
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from http.client import HTTPConnection, HTTPException, HTTPResponse
from typing import Any
from urllib.parse import urlsplit

HOST_VARIABLE = "OLLAMA_HOST"
DEFAULT_PORT = 11434
CONNECT_TIMEOUT = 5
# Nothing arrives while the model is loaded and reads the prompt, which takes minutes on a slow
# computer. This only makes sure that a stuck Ollama doesn't keep Tuxly waiting forever.
SILENCE_TIMEOUT = 30 * 60
MAX_ERROR_BYTES = 64 * 1024


class OllamaError(Exception):
    """Ollama answered with an error. `status` is None if it came after the answer had started."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class OllamaUnreachable(Exception):
    """Nothing listens at the address."""


class OllamaLost(Exception):
    """The connection broke, or nothing came for too long."""


class NotThisComputer(Exception):
    """The settings point to an Ollama on another computer."""


def local_address(setting: str | None = None) -> tuple[str, int]:
    """Where Ollama listens, from the same variable that Ollama itself reads.

    Only this computer is accepted. Host names are never looked up, because the answer could be
    any computer.
    """
    setting = (os.environ.get(HOST_VARIABLE, "") if setting is None else setting).strip(" \"'")
    refused = NotThisComputer(
        f"{HOST_VARIABLE} is set to {setting!r}, but the offline model must run on this computer. "
        f"Unset {HOST_VARIABLE}, or set it to an address such as 127.0.0.1:{DEFAULT_PORT}."
    )
    try:
        parts = urlsplit(setting if "://" in setting else f"//{setting}")
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise refused from None
    if parts.scheme not in ("", "http") or parts.username is not None or parts.path.strip("/"):
        raise refused
    if host in ("", "localhost"):
        host = "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise refused from None
    # Ollama uses these to listen on every address, so it also listens on the local one.
    if address.is_unspecified:
        address = ipaddress.ip_address("127.0.0.1" if address.version == 4 else "::1")
    if not address.is_loopback:
        raise refused
    return str(address), DEFAULT_PORT if port is None else port


def _error_text(body: bytes) -> str:
    try:
        return str(json.loads(body)["error"])
    except (ValueError, KeyError, TypeError, RecursionError):
        return "it gave an answer that Tuxly doesn't understand"


def _parse_line(line: bytes) -> dict[str, Any]:
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise OllamaError("it gave an answer that Tuxly doesn't understand")
    if "error" in data:
        raise OllamaError(str(data["error"]))
    return data


class _Call:
    """One request, read by a thread, because the HTTP client waits. `stop` works at any time."""

    def __init__(self, address: tuple[str, int], path: str, body: dict[str, Any] | None) -> None:
        self._connection = HTTPConnection(*address, timeout=CONNECT_TIMEOUT)
        self._path = path
        self._body = body
        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._stopped = False

    def _open(self) -> HTTPResponse | None:
        self._connection.connect()
        with self._lock:
            if self._stopped:
                return None
            # The client forgets its socket once the answer starts, so keep it for `stop`.
            self._socket = self._connection.sock
        self._socket.settimeout(SILENCE_TIMEOUT)
        if self._body is None:
            self._connection.request("GET", self._path)
        else:
            headers = {"Content-Type": "application/json"}
            self._connection.request("POST", self._path, json.dumps(self._body), headers)
        return self._connection.getresponse()

    def read(self, received: Any) -> None:
        """Pass on each object as it arrives, then None or the exception that ended it."""
        try:
            response = self._open()
            if response is not None and response.status != 200:
                raise OllamaError(_error_text(response.read(MAX_ERROR_BYTES)), response.status)
            for line in response or ():
                if line.strip():
                    received(_parse_line(line))
            received(None)
        except (OSError, HTTPException) as error:
            kind = OllamaUnreachable if self._socket is None else OllamaLost
            received(kind(str(error) or type(error).__name__))
        except Exception as error:
            received(error)
        finally:
            self._connection.close()

    def stop(self) -> None:
        """Hang up. Ollama notices, and stops working on the answer."""
        with self._lock:
            self._stopped = True
            if self._socket is not None:
                # Fails if the connection is already closed.
                with suppress(OSError):
                    self._socket.shutdown(socket.SHUT_RDWR)


async def stream(
    address: tuple[str, int], path: str, body: dict[str, Any] | None = None
) -> AsyncGenerator[dict[str, Any], None]:
    """Yield the JSON objects of an answer as they arrive. Closing it early stops Ollama."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | Exception | None] = asyncio.Queue()
    call = _Call(address, path, body)
    loop.run_in_executor(
        None, call.read, lambda item: loop.call_soon_threadsafe(queue.put_nowait, item)
    )
    try:
        while (item := await queue.get()) is not None:
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        call.stop()


async def fetch(
    address: tuple[str, int], path: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return an answer that is a single JSON object."""
    async with aclosing(stream(address, path, body)) as items:
        async for item in items:
            return item
    raise OllamaError("it gave no answer")
