"""Stands in for Ollama in app-test.sh. It runs with the Python of the packaged app."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer({"version": "0.40.25"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self.answer({"capabilities": ["tools"], "model_info": {}})
            return
        last = body["messages"][-1]
        # From the second question on, the earlier ones are above it in the same message.
        question = last["content"].splitlines()[-1]
        if last["role"] == "tool":
            self.say({"content": "Scripted answer after a check"})
        elif question == "wait":
            threading.Event().wait()
        elif question == "check":
            call = {"function": {"name": "system_overview", "arguments": {}}}
            self.say({"content": "", "tool_calls": [call]})
        else:
            self.say({"content": f"Scripted answer to {question}"})

    def say(self, message):
        message = {"role": "assistant", **message}
        self.answer({"message": message, "done": True, "done_reason": "stop"})

    def answer(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode() + b"\n")

    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 11434), Handler)
server.daemon_threads = True
server.serve_forever()
