# Tuxly brain

The Python side of Tuxly. It holds the tools and the model backends, and provides the `tuxly ask`, `tuxly serve` and `tuxly memory` commands.

## Development setup

You need Python 3.11 or newer. From this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run the checks:

```bash
ruff check .
pytest
```

## Layout

- `src/tuxly_brain/cli.py`: the `tuxly` command
- `src/tuxly_brain/server.py`: the local server for the desktop window
- `src/tuxly_brain/tools/`: the tools, the registry that lists them, and Tuxly's memory
- `src/tuxly_brain/backends/`: the backend interface, and the one backend that exists so far
- `src/tuxly_brain/prompts/`: the system prompt
- `tests/`: the tests, which run no system commands and call no model

## Trying the server

Start it in one terminal:

```bash
tuxly serve --port 8765
```

It prints one line with the port and a token, which is new on every start. In a second terminal, with the virtual environment active, paste the token:

```bash
TOKEN="paste the token here"
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/system
websockets "ws://127.0.0.1:8765/chat?token=$TOKEN"
```

The last command opens a chat. Type a message and press Enter:

```json
{"type": "ask", "question": "how full are my disks?"}
```

Send `{"type": "stop"}` to cancel an answer, and press Ctrl+D to leave. The [message format](../docs/architecture.md#talking-to-the-brain) lists every message.

## Testing with a separate memory

Set `XDG_DATA_HOME` to a temporary folder to keep your own memory out of it:

```bash
XDG_DATA_HOME=$(mktemp -d) tuxly ask "which Wi-Fi chip do I have?"
```

## Adding a tool

1. Create a module in `tools/` with a function that returns text, and a `TOOL` that describes it.
2. Run commands only through `run_command`, with a fixed argument list. Validate every input and raise `ToolInputError` for bad ones.
3. Add it to `TOOLS` in `tools/__init__.py`. Every backend then offers it automatically.

Often no new tool is needed. The `run_readonly` tool runs any command listed in `tools/allowlist.yaml`, and the notes at the top of that file explain the format. Only add forms that can't change the system, and add the dangerous forms of the same command to the refused ones in `tests/test_run_readonly.py`.

See [the architecture overview](../docs/architecture.md) for how the brain fits into the rest of Tuxly.
