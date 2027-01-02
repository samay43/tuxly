"""Whether an address can be reached, tested against local sockets."""

import asyncio
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tuxly_brain.backends import connection


@pytest.fixture(autouse=True)
def short(monkeypatch):
    monkeypatch.setattr(connection, "CONNECT_TIMEOUT", 0.2)
    monkeypatch.setattr(connection, "TOTAL_TIMEOUT", 0.5)
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


def look(address):
    started = time.monotonic()
    problem = asyncio.run(connection.why_unreachable(address))
    assert time.monotonic() - started < 2
    return problem


@pytest.mark.parametrize("status", [200, 302, 401, 404, 503])
def test_any_answer_means_that_it_can_be_reached(status):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            requests.append((self.path, dict(self.headers)))
            self.send_response(status)
            # Following it would ask a stranger, and fail here.
            self.send_header("Location", "http://127.0.0.1:1/")
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        assert look(f"http://127.0.0.1:{server.server_port}") is None
    # It tells nothing about the question, the user or their key.
    [(path, headers)] = requests
    assert path in ("", "/")
    assert headers.keys() == {"Accept-Encoding", "Host", "User-Agent", "Connection"}
    assert headers["User-Agent"] == "tuxly"


def test_nobody_listens():
    assert look("http://127.0.0.1:1") == connection.NO_CONNECTION


def test_connected_but_nothing_answers():
    with socket.create_server(("127.0.0.1", 0)) as silent:
        address = f"https://127.0.0.1:{silent.getsockname()[1]}"
        assert look(address) == connection.NO_CONNECTION


def test_looking_up_the_name_hangs(monkeypatch):
    released = threading.Event()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: released.wait(30) and [])
    assert look("https://example.invalid") == connection.NO_CONNECTION
    released.set()


def test_a_sign_in_page_has_another_certificate(monkeypatch):
    def open_(*_, **__):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("Hostname mismatch"))

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    assert look("https://example.invalid") == connection.SOMETHING_ELSE
